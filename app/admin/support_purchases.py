from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, SupportPurchaseInquiry, User, utc_now
from ..security import extract_client_ip as _get_client_ip
from ..services.admin_audit import log_admin_audit
from ..services.support_purchase import purchase_inquiry_reference

router = APIRouter(prefix="/api/v1/admin/purchase-inquiries", tags=["Admin Purchase Inquiries"])

InquiryStatus = Literal["NEW", "IN_PROGRESS", "COMPLETED", "CANCELLED"]


class PurchaseInquiryListItem(BaseModel):
    id: int
    reference: str
    product_id: int | None
    product_name: str
    quantity: int
    status: str
    admin_note: str | None
    customer_telegram_id: int
    customer_username: str | None
    customer_first_name: str | None
    customer_last_name: str | None
    support_conversation_id: int | None
    created_at: datetime
    updated_at: datetime


class PurchaseInquiryListResponse(BaseModel):
    items: list[PurchaseInquiryListItem]
    total: int


class PurchaseInquiryUpdateRequest(BaseModel):
    status: InquiryStatus
    admin_note: str | None = Field(default=None, max_length=4000)


@router.get("", response_model=PurchaseInquiryListResponse)
def list_purchase_inquiries(
    status_filter: InquiryStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(get_current_admin),
) -> PurchaseInquiryListResponse:
    query = select(SupportPurchaseInquiry).options(joinedload(SupportPurchaseInquiry.customer))
    count_query = select(SupportPurchaseInquiry.id)
    if status_filter:
        query = query.where(SupportPurchaseInquiry.status == status_filter)
        count_query = count_query.where(SupportPurchaseInquiry.status == status_filter)
    total = int(db.scalar(select(func.count()).select_from(count_query.subquery())) or 0)
    inquiries = list(
        db.scalars(query.order_by(SupportPurchaseInquiry.created_at.desc()).offset(offset).limit(limit))
    )
    return PurchaseInquiryListResponse(
        items=[
            PurchaseInquiryListItem(
                id=item.id,
                reference=purchase_inquiry_reference(item.id),
                product_id=item.product_id,
                product_name=item.product_name,
                quantity=item.quantity,
                status=item.status,
                admin_note=item.admin_note,
                customer_telegram_id=item.telegram_user_id,
                customer_username=item.customer.username if item.customer else None,
                customer_first_name=item.customer.first_name if item.customer else None,
                customer_last_name=item.customer.last_name if item.customer else None,
                support_conversation_id=item.support_conversation_id,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in inquiries
        ],
        total=total,
    )


@router.patch("/{inquiry_id}", response_model=PurchaseInquiryListItem)
def update_purchase_inquiry(
    inquiry_id: int,
    body: PurchaseInquiryUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> PurchaseInquiryListItem:
    inquiry = db.get(SupportPurchaseInquiry, inquiry_id)
    if inquiry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Purchase inquiry not found")

    old_status = inquiry.status
    old_note = inquiry.admin_note
    inquiry.status = body.status
    inquiry.admin_note = body.admin_note.strip() if body.admin_note and body.admin_note.strip() else None
    inquiry.handled_by_admin_id = admin.id or None
    if body.status == "COMPLETED" and old_status != "COMPLETED":
        inquiry.completed_at = utc_now()
    db.commit()
    db.refresh(inquiry)

    log_admin_audit(
        db=db,
        action="SUPPORT_PURCHASE_INQUIRY_UPDATED",
        admin_user_id=admin.id or None,
        resource_type="support_purchase_inquiry",
        resource_id=str(inquiry.id),
        details={
            "status": {"from": old_status, "to": inquiry.status},
            "admin_note_changed": old_note != inquiry.admin_note,
        },
        ip_address=_get_client_ip(request),
    )

    customer = db.get(User, inquiry.user_id) if inquiry.user_id is not None else None
    return PurchaseInquiryListItem(
        id=inquiry.id,
        reference=purchase_inquiry_reference(inquiry.id),
        product_id=inquiry.product_id,
        product_name=inquiry.product_name,
        quantity=inquiry.quantity,
        status=inquiry.status,
        admin_note=inquiry.admin_note,
        customer_telegram_id=inquiry.telegram_user_id,
        customer_username=customer.username if customer else None,
        customer_first_name=customer.first_name if customer else None,
        customer_last_name=customer.last_name if customer else None,
        support_conversation_id=inquiry.support_conversation_id,
        created_at=inquiry.created_at,
        updated_at=inquiry.updated_at,
    )
