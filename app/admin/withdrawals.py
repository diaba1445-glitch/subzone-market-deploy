"""app/admin/withdrawals.py

Admin REST API Router for Customer EGP Wallet Withdrawals Governance.
Wallet Economy v2.7 — Phase 7B:
  - Full governance lifecycle: approve, reject, dispatch, takeover, extend lease, settle, fail
  - Audited plaintext destination reveal (claimant-gated) and emergency reveal (superadmin only)
  - Caller-owned transaction commit boundary: exactly 1 db.commit() per successful mutation
  - Optimistic concurrency control via expected_updated_at -> HTTP 409 STALE_UPDATED_AT
  - Destination accounts masked by default across all lists and detail responses
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin, require_admin, require_superadmin
from ..db import get_db
from ..models import AdminUser, User, UserWallet, WithdrawalRequest, utc_now
from ..services.wallet_service import WalletService
from ..services.withdrawal_service import (
    ClaimFencedError,
    ClaimNotStaleError,
    ExternalPayoutReferenceConflictError,
    InvalidStateTransitionError,
    StaleOptimisticTokenError,
    UnauthorizedClaimantError,
    WithdrawalNotFoundError,
    WithdrawalService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/withdrawals", tags=["Admin Withdrawals"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class AdminWithdrawalListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_withdrawal_id: str
    customer_id: int
    wallet_id: int
    amount: Decimal
    currency: str
    status: str
    destination_type: str
    destination_account: str  # Masked
    external_payout_reference: str | None = None
    processing_claimed_by_admin_id: int | None = None
    claim_expires_at: datetime | None = None
    claim_generation: int
    is_claim_stale: bool
    created_at: datetime
    updated_at: datetime
    terminal_at: datetime | None = None


class AdminWithdrawalsListResponse(BaseModel):
    items: list[AdminWithdrawalListItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminWithdrawalDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_withdrawal_id: str
    customer_id: int
    customer_username: str | None = None
    customer_telegram_user_id: int | None = None
    wallet_id: int
    wallet_balance: Decimal
    wallet_locked_balance: Decimal
    amount: Decimal
    currency: str
    status: str
    destination_type: str
    destination_account: str  # Masked
    external_payout_reference: str | None = None
    admin_notes: str | None = None
    failure_reason: str | None = None
    processed_by_admin_id: int | None = None
    processed_by_admin_username: str | None = None
    processing_claimed_by_admin_id: int | None = None
    processing_claimed_by_admin_username: str | None = None
    processing_claimed_at: datetime | None = None
    claim_expires_at: datetime | None = None
    claim_generation: int
    is_claim_stale: bool
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None = None
    dispatched_at: datetime | None = None
    paid_at: datetime | None = None
    terminal_at: datetime | None = None


class AdminWithdrawalActionRequest(BaseModel):
    expected_updated_at: datetime | None = Field(default=None, description="Concurrency token")


class AdminWithdrawalRejectRequest(BaseModel):
    reason: str = Field(..., min_length=1, description="Mandatory rejection reason")
    expected_updated_at: datetime | None = None


class AdminWithdrawalExtendLeaseRequest(BaseModel):
    caller_generation: int = Field(..., description="Current claim generation")
    minutes: int = Field(default=30, ge=5, le=120)


class AdminWithdrawalRevealRequest(BaseModel):
    caller_generation: int = Field(..., description="Current claim generation")


class AdminWithdrawalEmergencyRevealRequest(BaseModel):
    reason: str = Field(..., min_length=3, description="Audited emergency access justification")


class AdminWithdrawalSettleRequest(BaseModel):
    caller_generation: int = Field(..., description="Current claim generation")
    external_payout_reference: str = Field(..., min_length=1, description="External transaction reference from provider")
    expected_updated_at: datetime | None = None


class AdminWithdrawalFailRequest(BaseModel):
    caller_generation: int = Field(..., description="Current claim generation")
    failure_reason: str = Field(..., min_length=1, description="Permanent external failure reason")
    expected_updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Helper Serialization
# ---------------------------------------------------------------------------


def _build_detail_response(db: Session, w: WithdrawalRequest, now: datetime) -> AdminWithdrawalDetailResponse:
    customer = db.get(User, w.customer_id)
    wallet = db.get(UserWallet, w.wallet_id)
    processed_admin = db.get(AdminUser, w.processed_by_admin_id) if w.processed_by_admin_id else None
    claimed_admin = db.get(AdminUser, w.processing_claimed_by_admin_id) if w.processing_claimed_by_admin_id else None

    return AdminWithdrawalDetailResponse(
        id=w.id,
        internal_withdrawal_id=w.internal_withdrawal_id,
        customer_id=w.customer_id,
        customer_username=customer.username if customer else None,
        customer_telegram_user_id=customer.telegram_user_id if customer else None,
        wallet_id=w.wallet_id,
        wallet_balance=wallet.balance if wallet else Decimal("0.00"),
        wallet_locked_balance=wallet.locked_balance if wallet else Decimal("0.00"),
        amount=w.amount,
        currency=w.currency,
        status=w.status,
        destination_type=w.destination_type,
        destination_account=w.masked_destination_account,
        external_payout_reference=w.external_payout_reference,
        admin_notes=w.admin_notes,
        failure_reason=w.failure_reason,
        processed_by_admin_id=w.processed_by_admin_id,
        processed_by_admin_username=processed_admin.username if processed_admin else None,
        processing_claimed_by_admin_id=w.processing_claimed_by_admin_id,
        processing_claimed_by_admin_username=claimed_admin.username if claimed_admin else None,
        processing_claimed_at=w.processing_claimed_at,
        claim_expires_at=w.claim_expires_at,
        claim_generation=w.claim_generation,
        is_claim_stale=w.is_claim_stale(now),
        created_at=w.created_at,
        updated_at=w.updated_at,
        approved_at=w.approved_at,
        dispatched_at=w.dispatched_at,
        paid_at=w.paid_at,
        terminal_at=w.terminal_at,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=AdminWithdrawalsListResponse)
def list_admin_withdrawals(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    customer_id: int | None = Query(default=None),
    destination_type: str | None = Query(default=None),
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalsListResponse:
    """List withdrawal requests with filters and masked destinations."""
    now = utc_now()
    q = select(WithdrawalRequest)
    if status_filter:
        q = q.where(WithdrawalRequest.status == status_filter.strip().upper())
    if customer_id:
        q = q.where(WithdrawalRequest.customer_id == customer_id)
    if destination_type:
        q = q.where(WithdrawalRequest.destination_type == destination_type.strip().lower())

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    total_pages = max(1, -(-total // page_size)) if total > 0 else 1
    offset = (page - 1) * page_size

    rows = list(
        db.scalars(
            q.order_by(WithdrawalRequest.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
    )

    items = [
        AdminWithdrawalListItem(
            id=w.id,
            internal_withdrawal_id=w.internal_withdrawal_id,
            customer_id=w.customer_id,
            wallet_id=w.wallet_id,
            amount=w.amount,
            currency=w.currency,
            status=w.status,
            destination_type=w.destination_type,
            destination_account=w.masked_destination_account,
            external_payout_reference=w.external_payout_reference,
            processing_claimed_by_admin_id=w.processing_claimed_by_admin_id,
            claim_expires_at=w.claim_expires_at,
            claim_generation=w.claim_generation,
            is_claim_stale=w.is_claim_stale(now),
            created_at=w.created_at,
            updated_at=w.updated_at,
            terminal_at=w.terminal_at,
        )
        for w in rows
    ]

    return AdminWithdrawalsListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{id}", response_model=AdminWithdrawalDetailResponse)
def get_admin_withdrawal_detail(
    id: int,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Retrieve dossier of a withdrawal request with masked destination and claim metadata."""
    now = utc_now()
    w = db.get(WithdrawalRequest, id)
    if not w:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Withdrawal #{id} not found.")

    return _build_detail_response(db, w, now)


@router.post("/{id}/approve", response_model=AdminWithdrawalDetailResponse)
def approve_withdrawal_route(
    id: int,
    payload: AdminWithdrawalActionRequest = AdminWithdrawalActionRequest(),
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Approve a REQUESTED withdrawal."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.approve_withdrawal(
            withdrawal_id=id,
            admin_id=admin.id,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/reject", response_model=AdminWithdrawalDetailResponse)
def reject_withdrawal_route(
    id: int,
    payload: AdminWithdrawalRejectRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Reject a REQUESTED withdrawal with mandatory reason."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.reject_withdrawal(
            withdrawal_id=id,
            admin_id=admin.id,
            reason=payload.reason,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/dispatch", response_model=AdminWithdrawalDetailResponse)
def dispatch_withdrawal_route(
    id: int,
    payload: AdminWithdrawalActionRequest = AdminWithdrawalActionRequest(),
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Claim and dispatch an APPROVED withdrawal into PROCESSING."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.dispatch_withdrawal(
            withdrawal_id=id,
            admin_id=admin.id,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/claim-takeover", response_model=AdminWithdrawalDetailResponse)
def takeover_stale_claim_route(
    id: int,
    payload: AdminWithdrawalActionRequest = AdminWithdrawalActionRequest(),
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Take over an expired claim in PROCESSING status."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.takeover_stale_claim(
            withdrawal_id=id,
            admin_id=admin.id,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except ClaimNotStaleError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/extend-claim-lease", response_model=AdminWithdrawalDetailResponse)
def extend_claim_lease_route(
    id: int,
    payload: AdminWithdrawalExtendLeaseRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Extend active claim lease for current claimant."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.extend_claim_lease(
            withdrawal_id=id,
            admin_id=admin.id,
            caller_generation=payload.caller_generation,
            minutes=payload.minutes,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except UnauthorizedClaimantError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ClaimFencedError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/reveal-destination")
def reveal_destination_route(
    id: int,
    payload: AdminWithdrawalRevealRequest,
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Claimant unmasks destination during active PROCESSING. Audited atomically."""
    service = WithdrawalService(db)
    ip_addr = _get_client_ip(request)
    try:
        plaintext = service.reveal_destination(
            withdrawal_id=id,
            admin_id=admin.id,
            caller_generation=payload.caller_generation,
            ip_address=ip_addr,
        )
        # Commit audit log atomically
        db.commit()
        # Plaintext response returned ONLY AFTER successful commit
        return {"destination_account": plaintext}
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except UnauthorizedClaimantError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ClaimFencedError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/emergency-reveal-destination")
def emergency_reveal_destination_route(
    id: int,
    payload: AdminWithdrawalEmergencyRevealRequest,
    request: Request,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Superadmin emergency reveal with mandatory justification. Audited atomically."""
    service = WithdrawalService(db)
    ip_addr = _get_client_ip(request)
    try:
        plaintext = service.emergency_reveal_destination(
            withdrawal_id=id,
            admin_id=admin.id,
            reason=payload.reason,
            ip_address=ip_addr,
        )
        # Commit audit log atomically
        db.commit()
        # Plaintext returned ONLY AFTER successful commit
        return {"destination_account": plaintext}
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/settle", response_model=AdminWithdrawalDetailResponse)
def settle_withdrawal_route(
    id: int,
    payload: AdminWithdrawalSettleRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Finalize manual external payout with provider transaction reference."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.settle_withdrawal(
            withdrawal_id=id,
            admin_id=admin.id,
            caller_generation=payload.caller_generation,
            external_payout_reference=payload.external_payout_reference,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except UnauthorizedClaimantError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ClaimFencedError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ExternalPayoutReferenceConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception:
        db.rollback()
        raise


@router.post("/{id}/fail", response_model=AdminWithdrawalDetailResponse)
def fail_withdrawal_route(
    id: int,
    payload: AdminWithdrawalFailRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminWithdrawalDetailResponse:
    """Mark withdrawal as permanently failed externally and unlock funds."""
    now = utc_now()
    service = WithdrawalService(db)
    try:
        w = service.fail_withdrawal(
            withdrawal_id=id,
            admin_id=admin.id,
            caller_generation=payload.caller_generation,
            failure_reason=payload.failure_reason,
            expected_updated_at=payload.expected_updated_at,
        )
        db.commit()
        db.refresh(w)
        return _build_detail_response(db, w, now)
    except WithdrawalNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except StaleOptimisticTokenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers={"X-Error-Code": "STALE_UPDATED_AT"},
        )
    except UnauthorizedClaimantError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ClaimFencedError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except InvalidStateTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception:
        db.rollback()
        raise
