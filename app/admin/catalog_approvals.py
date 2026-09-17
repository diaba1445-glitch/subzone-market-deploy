from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, CatalogChange, Product, Provider
from ..schemas import (
    CatalogApprovalsCountResponse,
    CatalogChangeActionRequest,
    CatalogChangeBatchApproveRequest,
    CatalogChangeResponse,
)
from ..services.admin_audit import log_admin_audit
from ..services.catalog_approval_service import CatalogApprovalService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/catalog/changes", tags=["Admin Catalog Approvals"])


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _enrich_change_response(ch: CatalogChange) -> CatalogChangeResponse:
    prov_name = ch.provider.name if ch.provider else None
    prod_name = None
    if ch.product:
        prod_name = ch.product.display_name
    elif ch.proposed_data and isinstance(ch.proposed_data, dict):
        prod_name = ch.proposed_data.get("name")

    applied_ov = ch.proposed_data.get("applied_overrides") if isinstance(ch.proposed_data, dict) else None
    
    return CatalogChangeResponse(
        id=ch.id,
        provider_id=ch.provider_id,
        provider_name=prov_name,
        product_id=ch.product_id,
        product_name=prod_name,
        supplier_product_id=ch.supplier_product_id,
        change_type=ch.change_type,
        status=ch.status,
        current_data=ch.current_data or {},
        proposed_data=ch.proposed_data or {},
        created_at=ch.created_at,
        updated_at=ch.updated_at,
        reviewed_at=ch.reviewed_at,
        reviewed_by=ch.reviewed_by,
        review_note=ch.review_note,
        applied_overrides=applied_ov,
    )


@router.get("/count", response_model=CatalogApprovalsCountResponse, summary="Get pending catalog change count")
def get_pending_count(
    provider_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> CatalogApprovalsCountResponse:
    """Return count of pending catalog changes for notification badges."""
    service = CatalogApprovalService(db)
    count = service.count_pending_changes(provider_id=provider_id)
    return CatalogApprovalsCountResponse(pending_count=count)


@router.get("", response_model=list[CatalogChangeResponse], summary="List pending catalog changes")
def list_pending_changes(
    provider_id: int | None = Query(default=None),
    change_type: str | None = Query(default=None),
    product_id: int | None = Query(default=None, description="Filter pending changes for a specific product ID"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[CatalogChangeResponse]:
    """List pending catalog changes awaiting admin review and approval."""
    service = CatalogApprovalService(db)
    changes = service.list_pending_changes(
        provider_id=provider_id,
        change_type=change_type,
        product_id=product_id,
        page=page,
        page_size=page_size,
    )
    return [_enrich_change_response(ch) for ch in changes]


@router.post("/{change_id}/approve", response_model=CatalogChangeResponse, summary="Approve catalog change")
def approve_catalog_change(
    change_id: int,
    request: Request,
    body: CatalogChangeActionRequest | None = None,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> CatalogChangeResponse:
    """Approve a pending catalog change and publish it to the official catalog."""
    service = CatalogApprovalService(db)
    note = body.note if body else None
    try:
        approved = service.approve_change(change_id=change_id, admin_id=admin.id, note=note, overrides=body)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    applied_ov = approved.proposed_data.get("applied_overrides") if isinstance(approved.proposed_data, dict) else None

    log_admin_audit(
        db=db,
        action="CATALOG_CHANGE_APPROVED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="catalog_change",
        resource_id=str(change_id),
        details={
            "change_type": approved.change_type,
            "product_id": approved.product_id,
            "provider_id": approved.provider_id,
            "supplier_product_id": approved.supplier_product_id,
            "applied_overrides": applied_ov,
            "note": note,
        },
        ip_address=_get_client_ip(request),
    )

    return _enrich_change_response(approved)


@router.post("/{change_id}/reject", response_model=CatalogChangeResponse, summary="Reject catalog change")
def reject_catalog_change(
    change_id: int,
    request: Request,
    body: CatalogChangeActionRequest | None = None,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> CatalogChangeResponse:
    """Reject a pending catalog change without modifying the official catalog."""
    service = CatalogApprovalService(db)
    note = body.note if body else None
    try:
        rejected = service.reject_change(change_id=change_id, admin_id=admin.id, note=note)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    log_admin_audit(
        db=db,
        action="CATALOG_CHANGE_REJECTED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="catalog_change",
        resource_id=str(change_id),
        details={
            "change_type": rejected.change_type,
            "product_id": rejected.product_id,
            "provider_id": rejected.provider_id,
            "supplier_product_id": rejected.supplier_product_id,
            "note": note,
        },
        ip_address=_get_client_ip(request),
    )

    return _enrich_change_response(rejected)


@router.post("/batch-approve", summary="Batch approve catalog changes")
def batch_approve_catalog_changes(
    body: CatalogChangeBatchApproveRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> dict[str, Any]:
    """Batch approve multiple pending catalog changes."""
    service = CatalogApprovalService(db)
    approved_ids: list[int] = []
    errors: list[dict[str, Any]] = []

    for cid in body.change_ids:
        try:
            service.approve_change(change_id=cid, admin_id=admin.id, note=body.note)
            approved_ids.append(cid)
        except Exception as exc:
            errors.append({"change_id": cid, "error": str(exc)})

    log_admin_audit(
        db=db,
        action="CATALOG_CHANGES_BATCH_APPROVED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="catalog_change",
        resource_id="batch",
        details={
            "approved_count": len(approved_ids),
            "approved_ids": approved_ids,
            "errors": errors,
            "note": body.note,
        },
        ip_address=_get_client_ip(request),
    )

    return {
        "approved_count": len(approved_ids),
        "approved_ids": approved_ids,
        "errors": errors,
    }
