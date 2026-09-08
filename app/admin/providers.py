from __future__ import annotations

import logging
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, CatalogChange, Product, Provider
from ..schemas import AdminProviderResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/providers", tags=["Admin Providers"])


@router.get("", response_model=list[AdminProviderResponse], summary="List all providers with product and pending change counts")
def list_providers(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[AdminProviderResponse]:
    """Return all active supplier providers with aggregate counts."""
    providers = list(db.scalars(select(Provider).order_by(Provider.id.asc())))
    results: list[AdminProviderResponse] = []

    for prov in providers:
        prod_count = db.scalar(
            select(func.count()).select_from(Product).where(Product.provider_id == prov.id)
        ) or 0
        pending_count = db.scalar(
            select(func.count())
            .select_from(CatalogChange)
            .where(CatalogChange.provider_id == prov.id, CatalogChange.status == "PENDING")
        ) or 0

        results.append(
            AdminProviderResponse(
                id=prov.id,
                slug=prov.slug,
                name=prov.name,
                is_active=prov.is_active,
                product_count=prod_count,
                pending_changes_count=pending_count,
            )
        )

    return results
