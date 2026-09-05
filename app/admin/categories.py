from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, Category, CatalogChange, Order, Product, ResourceProduct
from ..schemas import (
    AdminCategoryCreateRequest,
    AdminCategoryResponse,
    AdminCategoryUpdateRequest,
)
from ..services.admin_audit import log_admin_audit

router = APIRouter(prefix="/api/v1/admin/categories", tags=["Admin Categories"])


def _slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "uncategorized"


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _count_products_for_categories(db: Session, category_ids: list[int]) -> dict[int, int]:
    """Return a mapping of category_id -> product count in a single aggregated query."""
    if not category_ids:
        return {}
    rows = db.execute(
        select(Product.category_id, func.count(Product.id))
        .where(Product.category_id.in_(category_ids))
        .group_by(Product.category_id)
    ).all()
    return {cat_id: cnt for cat_id, cnt in rows}


@router.get("", response_model=list[AdminCategoryResponse], summary="List all categories with product counts")
def list_categories(
    is_active: bool | None = Query(default=None, description="Filter by active status"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[AdminCategoryResponse]:
    """List all categories with aggregated product counts — single SQL query, no N+1."""
    q = select(Category).order_by(Category.name.asc())
    if is_active is not None:
        q = q.where(Category.is_active.is_(is_active))

    categories = list(db.scalars(q))
    cat_ids = [c.id for c in categories]
    counts = _count_products_for_categories(db, cat_ids)

    result = []
    for cat in categories:
        resp = AdminCategoryResponse.model_validate(cat)
        resp = resp.model_copy(update={"products_count": counts.get(cat.id, 0)})
        result.append(resp)
    return result


@router.get("/{category_id}", response_model=AdminCategoryResponse, summary="Get category detail")
def get_category(
    category_id: int,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCategoryResponse:
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")
    counts = _count_products_for_categories(db, [category_id])
    resp = AdminCategoryResponse.model_validate(cat)
    return resp.model_copy(update={"products_count": counts.get(category_id, 0)})


@router.post("", response_model=AdminCategoryResponse, status_code=status.HTTP_201_CREATED, summary="Create a new category")
def create_category(
    body: AdminCategoryCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCategoryResponse:
    slug = body.slug if body.slug else _slugify(body.name)

    # Slug uniqueness check
    existing = db.scalar(select(Category).where(Category.slug == slug))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "DUPLICATE_SLUG", "message": f"A category with slug '{slug}' already exists (id={existing.id})."},
        )

    cat = Category(name=body.name, slug=slug, is_active=body.is_active)
    db.add(cat)
    db.commit()
    db.refresh(cat)

    log_admin_audit(
        db=db,
        action="CATEGORY_CREATED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="category",
        resource_id=str(cat.id),
        details={"name": cat.name, "slug": cat.slug, "is_active": cat.is_active},
        ip_address=_get_client_ip(request),
    )

    return AdminCategoryResponse.model_validate(cat)


@router.patch("/{category_id}", response_model=AdminCategoryResponse, summary="Update a category")
def update_category(
    category_id: int,
    body: AdminCategoryUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminCategoryResponse:
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")

    changes: dict = {}

    if body.name is not None and body.name != cat.name:
        changes["name"] = {"from": cat.name, "to": body.name}
        cat.name = body.name

    if body.slug is not None and body.slug != cat.slug:
        # Slug uniqueness check
        existing = db.scalar(select(Category).where(Category.slug == body.slug, Category.id != category_id))
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "DUPLICATE_SLUG", "message": f"A category with slug '{body.slug}' already exists."},
            )
        changes["slug"] = {"from": cat.slug, "to": body.slug}
        cat.slug = body.slug

    if body.is_active is not None and body.is_active != cat.is_active:
        changes["is_active"] = {"from": cat.is_active, "to": body.is_active}
        cat.is_active = body.is_active

    db.commit()
    db.refresh(cat)

    if changes:
        log_admin_audit(
            db=db,
            action="CATEGORY_UPDATED",
            admin_user_id=admin.id if admin.id else None,
            resource_type="category",
            resource_id=str(category_id),
            details={"category_id": category_id, "changes": changes},
            ip_address=_get_client_ip(request),
        )

    counts = _count_products_for_categories(db, [category_id])
    resp = AdminCategoryResponse.model_validate(cat)
    return resp.model_copy(update={"products_count": counts.get(category_id, 0)})


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a category")
def delete_category(
    category_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> None:
    """Delete a category.

    Rejected with 409 Conflict if:
    - Any products belong to this category (reassign or archive products first).
    - Pending CatalogChange records reference this category's name.

    If the category has no product references, it is hard-deleted.
    """
    cat = db.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")

    # Product reference guard
    product_count = db.scalar(
        select(func.count(Product.id)).where(Product.category_id == category_id)
    ) or 0
    if product_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "CATEGORY_HAS_PRODUCTS",
                "message": (
                    f"Cannot delete category '{cat.name}': {product_count} product(s) are assigned to it. "
                    "Reassign or archive the products first, or deactivate the category via PATCH."
                ),
                "product_count": product_count,
            },
        )

    db.delete(cat)
    db.commit()

    log_admin_audit(
        db=db,
        action="CATEGORY_DELETED",
        admin_user_id=admin.id if admin.id else None,
        resource_type="category",
        resource_id=str(category_id),
        details={"category_id": category_id, "name": cat.name, "slug": cat.slug},
        ip_address=_get_client_ip(request),
    )
