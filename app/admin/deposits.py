"""app/admin/deposits.py

Admin REST API Router for Wallet Deposits Governance (BUG-05).

Endpoints:
  GET  /api/v1/admin/deposits               — paginated list with filters
  GET  /api/v1/admin/deposits/{id}          — deposit detail
  POST /api/v1/admin/deposits/{id}/complete — superadmin: manually complete a stuck deposit
  POST /api/v1/admin/deposits/{id}/fail     — superadmin: manually fail a stuck deposit

Access:
  - List and detail: any authenticated admin
  - complete / fail mutations: superadmin only
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin, require_superadmin
from ..db import get_db
from ..models import AdminUser, User, UserWallet, WalletDeposit
from ..services.deposit_service import DepositService
from ..services.wallet_service import WalletService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/deposits", tags=["Admin Deposits"])

_VALID_STATUSES = {"PENDING", "COMPLETED", "FAILED", "CANCELLED"}


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class AdminDepositItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_deposit_id: str
    customer_id: int
    wallet_id: int
    amount: Decimal
    currency: str
    status: str
    wallet_method: str
    wallet_number_last4: str | None = None
    deposit_amount_crypto: Decimal | None = None
    crypto_asset: str | None = None
    exchange_rate_snapshot: Decimal | None = None
    rate_source: str | None = None
    gateway_transaction_id: str | None = None
    gateway_reference: str | None = None
    provider_status: str | None = None
    failure_reason: str | None = None
    wallet_tx_id: int | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class AdminDepositDetail(AdminDepositItem):
    """Extended detail with customer username for operator context."""
    customer_username: str | None = None
    customer_telegram_id: int | None = None


class AdminDepositsListResponse(BaseModel):
    items: list[AdminDepositItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminDepositCompleteRequest(BaseModel):
    reason: str = Field(default="Manual completion by admin", max_length=255)


class AdminDepositFailRequest(BaseModel):
    reason: str = Field(default="Manual failure by admin", max_length=255)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_item(dep: WalletDeposit) -> AdminDepositItem:
    return AdminDepositItem(
        id=dep.id,
        internal_deposit_id=dep.internal_deposit_id,
        customer_id=dep.customer_id,
        wallet_id=dep.wallet_id,
        amount=dep.amount,
        currency=dep.currency,
        status=dep.status,
        wallet_method=dep.wallet_method,
        wallet_number_last4=dep.wallet_number_last4,
        deposit_amount_crypto=dep.deposit_amount_crypto,
        crypto_asset=dep.crypto_asset,
        exchange_rate_snapshot=dep.exchange_rate_snapshot,
        rate_source=dep.rate_source,
        gateway_transaction_id=dep.gateway_transaction_id,
        gateway_reference=dep.gateway_reference,
        provider_status=dep.provider_status,
        failure_reason=dep.failure_reason,
        wallet_tx_id=dep.wallet_tx_id,
        created_at=dep.created_at,
        updated_at=dep.updated_at,
        completed_at=dep.completed_at,
    )


def _get_deposit_or_404(deposit_id: int, db: Session) -> WalletDeposit:
    dep = db.get(WalletDeposit, deposit_id)
    if dep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deposit not found")
    return dep


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=AdminDepositsListResponse)
def list_deposits(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    status_filter: str | None = Query(default=None, alias="status"),
    customer_id: int | None = Query(default=None),
    wallet_method: str | None = Query(default=None),
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminDepositsListResponse:
    """List wallet deposits with optional filters. Available to all admins."""
    q = select(WalletDeposit)

    if status_filter:
        norm = status_filter.strip().upper()
        if norm not in _VALID_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid status '{status_filter}'. Allowed: {sorted(_VALID_STATUSES)}",
            )
        q = q.where(WalletDeposit.status == norm)

    if customer_id is not None:
        q = q.where(WalletDeposit.customer_id == customer_id)

    if wallet_method:
        q = q.where(WalletDeposit.wallet_method == wallet_method.lower().strip())

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    offset = (page - 1) * page_size
    deposits = list(
        db.scalars(
            q.order_by(WalletDeposit.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
    )
    total_pages = max(1, -(-total // page_size)) if total > 0 else 1

    logger.info(
        "admin_deposits_listed: admin_id=%s status=%s customer_id=%s count=%d",
        admin.id, status_filter, customer_id, len(deposits),
    )
    return AdminDepositsListResponse(
        items=[_to_item(d) for d in deposits],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{deposit_id}", response_model=AdminDepositDetail)
def get_deposit(
    deposit_id: int,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> AdminDepositDetail:
    """Fetch a single deposit by DB primary key."""
    dep = _get_deposit_or_404(deposit_id, db)
    customer_username: str | None = None
    customer_telegram_id: int | None = None
    if dep.customer:
        customer_username = dep.customer.username
        customer_telegram_id = dep.customer.telegram_user_id

    return AdminDepositDetail(
        id=dep.id,
        internal_deposit_id=dep.internal_deposit_id,
        customer_id=dep.customer_id,
        wallet_id=dep.wallet_id,
        amount=dep.amount,
        currency=dep.currency,
        status=dep.status,
        wallet_method=dep.wallet_method,
        wallet_number_last4=dep.wallet_number_last4,
        deposit_amount_crypto=dep.deposit_amount_crypto,
        crypto_asset=dep.crypto_asset,
        exchange_rate_snapshot=dep.exchange_rate_snapshot,
        rate_source=dep.rate_source,
        gateway_transaction_id=dep.gateway_transaction_id,
        gateway_reference=dep.gateway_reference,
        provider_status=dep.provider_status,
        failure_reason=dep.failure_reason,
        wallet_tx_id=dep.wallet_tx_id,
        created_at=dep.created_at,
        updated_at=dep.updated_at,
        completed_at=dep.completed_at,
        customer_username=customer_username,
        customer_telegram_id=customer_telegram_id,
    )


@router.post("/{deposit_id}/complete", response_model=AdminDepositItem)
def complete_deposit(
    deposit_id: int,
    body: AdminDepositCompleteRequest,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> AdminDepositItem:
    """Manually complete a stuck PENDING deposit and credit the customer's wallet.

    Requires superadmin. Idempotent: if the deposit is already COMPLETED, returns it as-is.
    This is the emergency operator action when a webhook was missed and polling hasn't caught up.
    """
    dep = db.scalar(select(WalletDeposit).where(WalletDeposit.id == deposit_id).with_for_update())
    if dep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deposit not found")

    if dep.status == "COMPLETED":
        return _to_item(dep)

    if dep.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot complete a deposit in status '{dep.status}'. Only PENDING deposits can be completed.",
        )

    try:
        svc = DepositService(db)
        svc.complete_deposit(dep, claimed_amount=dep.amount, event=None)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("admin_deposit_complete_failed: deposit_id=%s admin_id=%s", deposit_id, admin.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete deposit. Check server logs.",
        ) from exc

    logger.warning(
        "ADMIN_DEPOSIT_MANUALLY_COMPLETED: deposit_id=%s internal_id=%s amount=%s customer_id=%s admin_id=%s reason=%r",
        dep.id, dep.internal_deposit_id, dep.amount, dep.customer_id, admin.id, body.reason,
    )
    return _to_item(dep)


@router.post("/{deposit_id}/fail", response_model=AdminDepositItem)
def fail_deposit(
    deposit_id: int,
    body: AdminDepositFailRequest,
    admin: AdminUser = Depends(require_superadmin),
    db: Session = Depends(get_db),
) -> AdminDepositItem:
    """Manually fail a stuck PENDING deposit.

    Requires superadmin. Idempotent: if already FAILED, returns it as-is.
    Does NOT touch the wallet balance — failure only marks the deposit as terminal.
    """
    dep = db.scalar(select(WalletDeposit).where(WalletDeposit.id == deposit_id).with_for_update())
    if dep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deposit not found")

    if dep.status == "FAILED":
        return _to_item(dep)

    if dep.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot fail a deposit in status '{dep.status}'. Only PENDING deposits can be failed.",
        )

    dep.status = "FAILED"
    dep.failure_reason = body.reason[:500]
    dep.updated_at = datetime.now(UTC)
    db.commit()

    logger.warning(
        "ADMIN_DEPOSIT_MANUALLY_FAILED: deposit_id=%s internal_id=%s amount=%s customer_id=%s admin_id=%s reason=%r",
        dep.id, dep.internal_deposit_id, dep.amount, dep.customer_id, admin.id, body.reason,
    )
    return _to_item(dep)
