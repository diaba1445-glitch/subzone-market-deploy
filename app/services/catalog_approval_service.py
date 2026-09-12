from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, CatalogChange, Category, Product, Provider, ResourceProduct
from ..pricing import money

logger = logging.getLogger(__name__)


def slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "uncategorized"


class CatalogApprovalService:
    """Service governing the review, approval, and rejection of catalog changes.

    Enforces the architectural boundary between resource bot synchronization
    and the published official customer catalog:
      - All modifications to official Product records must pass through an atomic approval.
      - Protects against stale approvals if resource data changed since proposal creation.
      - Rejections leave the official catalog completely untouched.
      - Produces an immutable AuditLog record for every decision.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def count_pending_changes(self, provider_id: int | None = None) -> int:
        """Return the count of pending catalog changes, optionally filtered by provider."""
        query = select(func.count(CatalogChange.id)).where(CatalogChange.status == "PENDING")
        if provider_id is not None:
            query = query.where(CatalogChange.provider_id == provider_id)
        return self.db.scalar(query) or 0

    def list_pending_changes(
        self,
        provider_id: int | None = None,
        change_type: str | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> list[CatalogChange]:
        """List pending catalog changes ordered by creation time."""
        query = select(CatalogChange).where(CatalogChange.status == "PENDING")
        if provider_id is not None:
            query = query.where(CatalogChange.provider_id == provider_id)
        if change_type is not None:
            query = query.where(CatalogChange.change_type == change_type)

        offset = max(0, (page - 1) * page_size)
        query = query.order_by(CatalogChange.created_at.desc(), CatalogChange.id.desc()).offset(offset).limit(page_size)
        return list(self.db.scalars(query))

    def get_change(self, change_id: int) -> CatalogChange | None:
        """Get a catalog change by ID."""
        return self.db.get(CatalogChange, change_id)

    def approve_change(
        self,
        change_id: int,
        admin_id: int | None = None,
        note: str | None = None,
    ) -> CatalogChange:
        """Atomically approve and publish a pending catalog change.

        Validates the proposal against current ResourceProduct state to protect
        against stale approvals, applies the change to the official Product table,
        updates the change status to APPROVED, and writes an AuditLog.
        """
        change = self.db.scalar(
            select(CatalogChange)
            .where(CatalogChange.id == change_id)
            .with_for_update()
        )
        if change is None:
            raise ValueError(f"Catalog change {change_id} not found")
        if change.status != "PENDING":
            raise ValueError(f"Catalog change {change_id} is already {change.status}")

        rp = self.db.scalar(
            select(ResourceProduct)
            .where(
                ResourceProduct.provider_id == change.provider_id,
                ResourceProduct.supplier_product_id == change.supplier_product_id,
            )
            .with_for_update()
        )

        proposed = change.proposed_data or {}
        now = datetime.now(UTC)

        # ------------------------------------------------------------------
        # Stale Change Protection
        # ------------------------------------------------------------------
        if rp is not None:
            if change.change_type == "PRICE_CHANGE":
                prop_cost = Decimal(str(proposed.get("supplier_cost", "0")))
                if rp.supplier_cost != prop_cost:
                    change.status = "STALE"
                    change.reviewed_at = now
                    change.review_note = "Stale: supplier cost changed since proposal creation"
                    self.db.commit()
                    raise ValueError("This price change proposal is stale because the supplier cost has updated. Please review the new proposal.")
            elif change.change_type == "NEW_PRODUCT":
                prop_cost = Decimal(str(proposed.get("supplier_cost", "0")))
                if rp.supplier_cost != prop_cost or rp.name != proposed.get("name"):
                    change.status = "STALE"
                    change.reviewed_at = now
                    change.review_note = "Stale: product details changed since proposal creation"
                    self.db.commit()
                    raise ValueError("This new product proposal is stale because the resource details have updated. Please review the new proposal.")
            elif change.change_type == "PRODUCT_UPDATE":
                if proposed.get("name") and rp.name != proposed.get("name"):
                    change.status = "STALE"
                    change.reviewed_at = now
                    change.review_note = "Stale: product metadata changed since proposal creation"
                    self.db.commit()
                    raise ValueError("This product update proposal is stale because the resource details have updated. Please review the new proposal.")

        # ------------------------------------------------------------------
        # Execute official catalog mutation based on change_type
        # ------------------------------------------------------------------
        if change.change_type == "NEW_PRODUCT":
            category_name = str(proposed.get("category_name") or "Digital Products")
            cat_slug = slugify(category_name)
            category = self.db.scalar(select(Category).where(Category.slug == cat_slug))
            if category is None:
                category = Category(slug=cat_slug, name=category_name)
                self.db.add(category)
                self.db.flush()

            max_order = self.db.scalar(select(func.max(Product.display_order))) or 0
            supplier_cost = money(Decimal(str(proposed.get("supplier_cost", "0"))))
            customer_price = money(Decimal(str(proposed.get("customer_price", "0"))))
            suggested_price = money(Decimal(str(proposed.get("suggested_price") or proposed.get("customer_price", "0"))))

            prod_meta = proposed.get("product_metadata") or {}
            sup_raw = prod_meta.get("supplier_raw") or {}
            reseller_type = str(sup_raw.get("reseller_product_type") or proposed.get("product_type") or "").lower()
            is_team_invite = reseller_type == "team_invite" or bool(sup_raw.get("hidden_from_store")) or bool(proposed.get("hidden_from_store"))
            store_visible = not is_team_invite

            product = Product(
                provider_id=change.provider_id,
                supplier_product_id=change.supplier_product_id,
                name=str(proposed.get("name", "Product")),
                description=str(proposed.get("description")) if proposed.get("description") is not None else None,
                category_id=category.id,
                supplier_cost=supplier_cost,
                customer_price=customer_price,
                suggested_price=suggested_price,
                currency=str(proposed.get("currency", "EGP")),
                availability=bool(proposed.get("availability", True)),
                store_visible=store_visible,
                display_order=max_order + 10,
                duration=str(proposed.get("duration")) if proposed.get("duration") is not None else None,
                delivery_type=str(proposed.get("delivery_type")) if proposed.get("delivery_type") is not None else None,
                product_metadata=proposed.get("product_metadata") or {},
                is_active=True,
                last_synced_at=now,
            )
            self.db.add(product)
            self.db.flush()

            if rp is not None:
                rp.product_id = product.id
            change.product_id = product.id

        elif change.change_type == "PRICE_CHANGE":
            product = self.db.get(Product, change.product_id) if change.product_id else None
            if product is None:
                product = self.db.scalar(
                    select(Product).where(
                        Product.provider_id == change.provider_id,
                        Product.supplier_product_id == change.supplier_product_id,
                    )
                )
            if product is None:
                raise ValueError("Target official product not found for price change")

            product.supplier_cost = money(Decimal(str(proposed.get("supplier_cost", product.supplier_cost))))
            product.suggested_price = money(Decimal(str(proposed.get("suggested_price", product.suggested_price or product.customer_price))))
            
            # If no manual override is active, update the official selling price
            if product.customer_price_override_egp is None:
                product.customer_price = money(Decimal(str(proposed.get("customer_price", product.customer_price))))
            if "availability" in proposed:
                product.availability = bool(proposed["availability"])
            product.last_synced_at = now

        elif change.change_type == "PRODUCT_UPDATE":
            product = self.db.get(Product, change.product_id) if change.product_id else None
            if product is None:
                product = self.db.scalar(
                    select(Product).where(
                        Product.provider_id == change.provider_id,
                        Product.supplier_product_id == change.supplier_product_id,
                    )
                )
            if product is None:
                raise ValueError("Target official product not found for product update")

            if "name" in proposed and proposed["name"]:
                product.name = str(proposed["name"])
            if "description" in proposed:
                product.description = str(proposed["description"]) if proposed["description"] is not None else None
            if "duration" in proposed:
                product.duration = str(proposed["duration"]) if proposed["duration"] is not None else None
            if "delivery_type" in proposed:
                product.delivery_type = str(proposed["delivery_type"]) if proposed["delivery_type"] is not None else None
            product.last_synced_at = now

        elif change.change_type in ("PRODUCT_DISABLE", "PRODUCT_REMOVE"):
            product = self.db.get(Product, change.product_id) if change.product_id else None
            if product is None:
                product = self.db.scalar(
                    select(Product).where(
                        Product.provider_id == change.provider_id,
                        Product.supplier_product_id == change.supplier_product_id,
                    )
                )
            if product is not None:
                product.is_active = False
                if change.change_type == "PRODUCT_REMOVE":
                    product.store_visible = False
                product.last_synced_at = now

        # Mark change approved
        change.status = "APPROVED"
        change.reviewed_at = now
        change.reviewed_by = admin_id
        change.review_note = note

        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_id) if admin_id is not None else "system",
            event_type="CATALOG_CHANGE_APPROVED",
            details={
                "change_id": change.id,
                "change_type": change.change_type,
                "product_id": change.product_id,
                "provider_id": change.provider_id,
                "supplier_product_id": change.supplier_product_id,
                "proposed_data": proposed,
                "review_note": note,
            },
        )
        self.db.add(audit)
        self.db.commit()

        # Trigger broadcast draft creation/updates for catalog mutations
        try:
            from ..services.broadcast_draft_service import BroadcastDraftService
            bds = BroadcastDraftService(self.db)
            if change.change_type == "NEW_PRODUCT" and change.product_id:
                p = self.db.get(Product, change.product_id)
                if p and p.is_active and p.store_visible:
                    bds.on_product_created(p)
            elif change.change_type == "PRICE_CHANGE" and change.product_id:
                p = self.db.get(Product, change.product_id)
                old_p = Decimal(str(change.current_data.get("customer_price", 0)))
                new_p = Decimal(str(change.proposed_data.get("customer_price", 0)))
                if p and new_p < old_p:
                    bds.on_price_changed(p, old_price=old_p, new_price=new_p)
        except Exception as exc:
            logger.warning("Failed to trigger auto broadcast draft for catalog change #%s: %s", change.id, exc)

        return change

    def reject_change(
        self,
        change_id: int,
        admin_id: int | None = None,
        note: str | None = None,
    ) -> CatalogChange:
        """Reject a pending catalog change.

        The official Product table is NOT touched. The change record status is set
        to REJECTED and an AuditLog is recorded.
        """
        change = self.db.scalar(
            select(CatalogChange)
            .where(CatalogChange.id == change_id)
            .with_for_update()
        )
        if change is None:
            raise ValueError(f"Catalog change {change_id} not found")
        if change.status != "PENDING":
            raise ValueError(f"Catalog change {change_id} is already {change.status}")

        now = datetime.now(UTC)
        change.status = "REJECTED"
        change.reviewed_at = now
        change.reviewed_by = admin_id
        change.review_note = note

        audit = AuditLog(
            actor_type="admin",
            actor_id=str(admin_id) if admin_id is not None else "system",
            event_type="CATALOG_CHANGE_REJECTED",
            details={
                "change_id": change.id,
                "change_type": change.change_type,
                "product_id": change.product_id,
                "provider_id": change.provider_id,
                "supplier_product_id": change.supplier_product_id,
                "review_note": note,
            },
        )
        self.db.add(audit)
        self.db.commit()
        return change
