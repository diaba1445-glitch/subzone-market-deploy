"""app/admin/wallet_adjustments.py

Admin REST API Router for Manual Wallet Adjustments (Wallet Economy v2.7 - GAP-07).

Endpoints:
  POST /api/v1/admin/wallets/{wallet_id}/credit  - superadmin: credit a customer wallet
  POST /api/v1/admin/wallets/{wallet_id}/debit   - superadmin: debit a customer wallet

Rules:
  - Superadmin only (require_superadmin).
  - Mandatory non-empty reason field persisted in audit log.
  - Amount must be > 0, quantized to 2 decimal places.
  - Uses WalletService.credit(type="ADMIN_CREDIT") / debit(type="ADMIN_DEBIT").
  - Pessimistic wallet lock (get_wallet_for_update) before mutation.
  - AdminAuditLog entry on every successful mutation.
  - Caller-owned single db.commit() at end of successful path.
"""
from __future__ import annotations

import logging
import secrets
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin, require_superadmin
from ..db import get_db
from ..models import AdminUser, UserWallet
from ..services.admin_audit import log_admin_audit
from ..services.wallet_service import (
    InsufficientFundsError,
    InvalidAmountError,
    WalletFrozenError,
    WalletNotFoundError,
    WalletService,
    quantize_money,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/admin/wallets",
    tags=["Admin Wallet Adjustments"],
)


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class WalletAdjustmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(..., gt=0, description="Positive amount in EGP")
    reason: str = Field(..., min_length=1, max_length=500, description="Mandatory justification")
    idempotency_key: str | None = Field(
        default=None,
        max_length=64,
        description="Optional client idempotency key to prevent duplicate mutations",
    )

    @field_validator("reason")
    @classmethod
    def validate_reason_non_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Reason cannot be empty or whitespace only")
        return stripped


class WalletAdjustmentResponse(BaseModel):
    wallet_id: int
    customer_id: int
    transaction_id: int
    amount: Decimal
    new_balance: Decimal
    currency: str
    adjustment_type: str
    reason: str
    adjusted_at: datetime


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/{wallet_id}/credit",
    response_model=WalletAdjustmentResponse,
    dependencies=[Depends(require_superadmin)],
    summary="Manually credit a customer EGP wallet (superadmin only)",
)
def admin_credit_wallet(
    wallet_id: int,
    body: WalletAdjustmentRequest,
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> WalletAdjustmentResponse:
    """Credit a customer wallet with ADMIN_CREDIT transaction type.

    Superadmin only. Requires a non-empty reason. Creates an immutable
    WalletTransaction and an AdminAuditLog entry.
    """
    q_amount = quantize_money(body.amount)
    reason = body.reason.strip()

    wallet_svc = WalletService(db)

    wallet = db.get(UserWallet, wallet_id)
    if wallet is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wallet not found")
    wallet = wallet_svc.get_wallet_for_update(wallet_id)

    if wallet.status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Wallet is '{wallet.status}'. Cannot credit a non-ACTIVE wallet.",
        )

    idem_key = body.idempotency_key or f"admin_credit:{wallet_id}:{secrets.token_hex(8)}"
    ref_id = f"admin_credit:{wallet_id}:{admin.id}:{idem_key}"

    try:
        tx = wallet_svc.credit(
            wallet_id=wallet_id,
            amount=q_amount,
            type="ADMIN_CREDIT",
            reference_type="admin_adjustment",
            reference_id=ref_id,
            idempotency_key=idem_key,
            description=f"Admin credit by {admin.username}: {reason}",
            metadata={"admin_id": admin.id, "reason": reason},
        )
    except (WalletNotFoundError, InvalidAmountError, WalletFrozenError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        logger.exception("admin_credit_wallet_failed: wallet_id=%s admin_id=%s", wallet_id, admin.id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Adjustment failed") from exc

    log_admin_audit(
        db=db,
        admin_user_id=admin.id,
        action="ADMIN_WALLET_CREDIT",
        resource_type="wallet",
        resource_id=str(wallet_id),
        ip_address=_get_client_ip(request),
        details={
            "amount": str(q_amount),
            "currency": wallet.currency,
            "reason": reason,
            "tx_id": tx.id,
            "balance_before": str(tx.balance_after - q_amount),
            "balance_after": str(tx.balance_after),
            "customer_id": wallet.customer_id,
        },
        commit=False,
    )

    db.commit()

    logger.info(
        "admin_wallet_credit: wallet_id=%s amount=%s admin_id=%s tx_id=%s",
        wallet_id, q_amount, admin.id, tx.id,
    )

    return WalletAdjustmentResponse(
        wallet_id=wallet_id,
        customer_id=wallet.customer_id,
        transaction_id=tx.id,
        amount=q_amount,
        new_balance=tx.balance_after,
        currency=wallet.currency,
        adjustment_type="ADMIN_CREDIT",
        reason=reason,
        adjusted_at=datetime.now(UTC),
    )


@router.post(
    "/{wallet_id}/debit",
    response_model=WalletAdjustmentResponse,
    dependencies=[Depends(require_superadmin)],
    summary="Manually debit a customer EGP wallet (superadmin only)",
)
def admin_debit_wallet(
    wallet_id: int,
    body: WalletAdjustmentRequest,
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> WalletAdjustmentResponse:
    """Debit a customer wallet with ADMIN_DEBIT transaction type.

    Superadmin only. Requires a non-empty reason. Will fail if balance
    is insufficient. Creates an immutable WalletTransaction and an
    AdminAuditLog entry.
    """
    q_amount = quantize_money(body.amount)
    reason = body.reason.strip()

    wallet_svc = WalletService(db)

    wallet = db.get(UserWallet, wallet_id)
    if wallet is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wallet not found")
    wallet = wallet_svc.get_wallet_for_update(wallet_id)

    if wallet.status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Wallet is '{wallet.status}'. Cannot debit a non-ACTIVE wallet.",
        )

    idem_key = body.idempotency_key or f"admin_debit:{wallet_id}:{secrets.token_hex(8)}"
    ref_id = f"admin_debit:{wallet_id}:{admin.id}:{idem_key}"

    balance_before = wallet.balance

    try:
        tx = wallet_svc.debit(
            wallet_id=wallet_id,
            amount=q_amount,
            type="ADMIN_DEBIT",
            reference_type="admin_adjustment",
            reference_id=ref_id,
            idempotency_key=idem_key,
            description=f"Admin debit by {admin.username}: {reason}",
            metadata={"admin_id": admin.id, "reason": reason},
        )
    except InsufficientFundsError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except (WalletNotFoundError, InvalidAmountError, WalletFrozenError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except Exception as exc:
        logger.exception("admin_debit_wallet_failed: wallet_id=%s admin_id=%s", wallet_id, admin.id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Adjustment failed") from exc

    log_admin_audit(
        db=db,
        admin_user_id=admin.id,
        action="ADMIN_WALLET_DEBIT",
        resource_type="wallet",
        resource_id=str(wallet_id),
        ip_address=_get_client_ip(request),
        details={
            "amount": str(q_amount),
            "currency": wallet.currency,
            "reason": reason,
            "tx_id": tx.id,
            "balance_before": str(balance_before),
            "balance_after": str(tx.balance_after),
            "customer_id": wallet.customer_id,
        },
        commit=False,
    )

    db.commit()

    logger.info(
        "admin_wallet_debit: wallet_id=%s amount=%s admin_id=%s tx_id=%s",
        wallet_id, q_amount, admin.id, tx.id,
    )

    return WalletAdjustmentResponse(
        wallet_id=wallet_id,
        customer_id=wallet.customer_id,
        transaction_id=tx.id,
        amount=q_amount,
        new_balance=tx.balance_after,
        currency=wallet.currency,
        adjustment_type="ADMIN_DEBIT",
        reason=reason,
        adjusted_at=datetime.now(UTC),
    )
