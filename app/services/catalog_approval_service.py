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


ALLOWED_OVERRIDE_KEYS: frozenset[str] = frozenset({
    "customer_price",
    "custom_name",
    "name",
    "category_id",
    "store_visible",
    "description",
    "duration",
    "delivery_type",
    "note",
})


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

    def _get_target_product_for_update(self, change: CatalogChange) -> Product | None:
        """Acquire a row-level lock on the target official Product for mutation."""
        stmt = select(Product)
        if change.product_id:
            stmt = stmt.where(Product.id == change.product_id)
        else:
            stmt = stmt.where(
                Product.provider_id == change.provider_id,
                Product.supplier_product_id == change.supplier_product_id,
            )
        return self.db.scalar(stmt.with_for_update())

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
        product_id: int | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> list[CatalogChange]:
        """List pending catalog changes ordered by creation time."""
        query = select(CatalogChange).where(CatalogChange.status == "PENDING")
        if provider_id is not None:
            query = query.where(CatalogChange.provider_id == provider_id)
        if change_type is not None:
            query = query.where(CatalogChange.change_type == change_type)
        if product_id is not None:
            prod = self.db.get(Product, product_id)
            if prod:
                from sqlalchemy import or_, and_
                query = query.where(
                    or_(
                        CatalogChange.product_id == product_id,
                        and_(
                            CatalogChange.provider_id == prod.provider_id,
                            CatalogChange.supplier_product_id == str(prod.supplier_product_id),
                        ),
                    )
                )
            else:
                query = query.where(CatalogChange.product_id == product_id)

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
        overrides: Any | None = None,
    ) -> CatalogChange:
        """Atomically approve and publish a pending catalog change.

        Validates the proposal against current ResourceProduct state to protect
        against stale approvals, applies the change (plus any conditioned overrides)
        to the official Product table, updates the change status to APPROVED,
        and writes an AuditLog.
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

        proposed = dict(change.proposed_data or {})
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
        # Atomic Mutation Transaction
        # ------------------------------------------------------------------
        try:
            # ------------------------------------------------------------------
            # Extract and Validate Conditioned Overrides
            # ------------------------------------------------------------------
            ov_dict: dict[str, Any] = {}
            if overrides is not None:
                if hasattr(overrides, "model_dump"):
                    raw_dict = overrides.model_dump(exclude_unset=True)
                elif isinstance(overrides, dict):
                    raw_dict = {k: v for k, v in overrides.items() if v is not None}
                else:
                    raw_dict = {}
                # Strict allowlist: strip any unsupported fields to prevent mass-assignment
                ov_dict = {k: v for k, v in raw_dict.items() if k in ALLOWED_OVERRIDE_KEYS and v is not None}

            # Authoritative supplier procurement cost check
            auth_supplier_cost: Decimal
            if rp is not None and rp.supplier_cost is not None:
                auth_supplier_cost = money(rp.supplier_cost)
            elif proposed.get("supplier_cost") is not None:
                auth_supplier_cost = money(Decimal(str(proposed["supplier_cost"])))
            else:
                auth_supplier_cost = Decimal("0")

            # 1. Customer price override validation
            custom_price: Decimal | None = None
            if "customer_price" in ov_dict and ov_dict["customer_price"] is not None:
                try:
                    custom_price = money(Decimal(str(ov_dict["customer_price"])))
                except Exception as exc:
                    raise ValueError(f"Invalid customer price: {ov_dict['customer_price']}") from exc

                if custom_price <= 0:
                    raise ValueError("Customer price must be greater than 0")
                if custom_price < auth_supplier_cost:
                    raise ValueError(
                        f"Customer price ({custom_price} EGP) cannot be lower than supplier procurement cost ({auth_supplier_cost} EGP)"
                    )

            # 2. Category override validation
            selected_category: Category | None = None
            if "category_id" in ov_dict and ov_dict["category_id"] is not None:
                try:
                    cat_id = int(ov_dict["category_id"])
                except (ValueError, TypeError) as exc:
                    raise ValueError(f"Invalid category ID: {ov_dict['category_id']}") from exc

                selected_category = self.db.get(Category, cat_id)
                if selected_category is None:
                    raise ValueError(f"Category ID {cat_id} not found")
                if not selected_category.is_active:
                    raise ValueError(f"Category '{selected_category.name}' is inactive")

            # 3. Custom display name override
            custom_name_override: str | None = None
            if "custom_name" in ov_dict and ov_dict["custom_name"] is not None:
                custom_name_override = str(ov_dict["custom_name"]).strip() or None
            elif "name" in ov_dict and ov_dict["name"] is not None:
                custom_name_override = str(ov_dict["name"]).strip() or None

            # 4. Store visibility override
            store_visible_override: bool | None = None
            if "store_visible" in ov_dict and ov_dict["store_visible"] is not None:
                store_visible_override = bool(ov_dict["store_visible"])

            # 5. Description, duration, delivery type overrides
            description_override: str | None = None
            if "description" in ov_dict and ov_dict["description"] is not None:
                description_override = str(ov_dict["description"]).strip()

            duration_override: str | None = None
            if "duration" in ov_dict and ov_dict["duration"] is not None:
                duration_override = str(ov_dict["duration"]).strip()

            delivery_type_override: str | None = None
            if "delivery_type" in ov_dict and ov_dict["delivery_type"] is not None:
                delivery_type_override = str(ov_dict["delivery_type"]).strip()

            # 6. Review note fallback
            effective_note = note
            if not effective_note and ov_dict.get("note"):
                effective_note = str(ov_dict["note"]).strip()

            # Track pre-change availability for restock detection
            was_effective_available = False
            if change.product_id:
                _p_pre = self.db.get(Product, change.product_id)
                if _p_pre:
                    try:
                        from ..services.broadcast_draft_service import BroadcastDraftService
                        _bds_pre = BroadcastDraftService(self.db)
                        was_effective_available = (
                            _p_pre.is_active
                            and _p_pre.store_visible
                            and _p_pre.availability
                            and _bds_pre._get_product_available_quantity(_p_pre) > 0
                        )
                    except Exception:
                        was_effective_available = False

            # ------------------------------------------------------------------
            # Execute official catalog mutation based on change_type
            # ------------------------------------------------------------------
            if change.change_type == "NEW_PRODUCT":
                if selected_category is not None:
                    category = selected_category
                else:
                    category_name = str(proposed.get("category_name") or "Digital Products")
                    cat_slug = slugify(category_name)
                    category = self.db.scalar(select(Category).where(Category.slug == cat_slug))
                    if category is None:
                        category = Category(slug=cat_slug, name=category_name)
                        self.db.add(category)
                        self.db.flush()

                max_order = self.db.scalar(select(func.max(Product.display_order))) or 0
                supplier_cost = money(Decimal(str(proposed.get("supplier_cost", "0"))))
                suggested_price = money(Decimal(str(proposed.get("suggested_price") or proposed.get("customer_price", "0"))))

                if custom_price is not None:
                    final_customer_price = custom_price
                    price_override_val: Decimal | None = custom_price
                else:
                    final_customer_price = money(Decimal(str(proposed.get("customer_price", "0"))))
                    price_override_val = None

                prod_meta = proposed.get("product_metadata") or {}
                sup_raw = prod_meta.get("supplier_raw") or {}
                reseller_type = str(sup_raw.get("reseller_product_type") or proposed.get("product_type") or "").lower()
                is_team_invite = reseller_type == "team_invite" or bool(sup_raw.get("hidden_from_store")) or bool(proposed.get("hidden_from_store"))

                if store_visible_override is not None:
                    store_visible = store_visible_override
                else:
                    store_visible = not is_team_invite

                raw_prod_name = str(proposed.get("name", "Product"))
                c_name = custom_name_override if custom_name_override is not None else None

                desc = description_override if description_override is not None else (
                    str(proposed.get("description")) if proposed.get("description") is not None else None
                )
                dur = duration_override if duration_override is not None else (
                    str(proposed.get("duration")) if proposed.get("duration") is not None else None
                )
                deliv = delivery_type_override if delivery_type_override is not None else (
                    str(proposed.get("delivery_type")) if proposed.get("delivery_type") is not None else None
                )

                product = Product(
                    provider_id=change.provider_id,
                    supplier_product_id=change.supplier_product_id,
                    name=raw_prod_name,
                    custom_name=c_name,
                    description=desc,
                    category_id=category.id,
                    supplier_cost=supplier_cost,
                    customer_price=final_customer_price,
                    suggested_price=suggested_price,
                    customer_price_override_egp=price_override_val,
                    currency=str(proposed.get("currency", "EGP")),
                    availability=bool(proposed.get("availability", True)),
                    store_visible=store_visible,
                    display_order=max_order + 10,
                    duration=dur,
                    delivery_type=deliv,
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
                product = self._get_target_product_for_update(change)
                if product is None:
                    raise ValueError("Target official product not found for price change")

                product.supplier_cost = money(Decimal(str(proposed.get("supplier_cost", product.supplier_cost))))
                product.suggested_price = money(Decimal(str(proposed.get("suggested_price", product.suggested_price or product.customer_price))))

                if custom_price is not None:
                    product.customer_price = custom_price
                    product.customer_price_override_egp = custom_price
                elif product.customer_price_override_egp is None:
                    product.customer_price = money(Decimal(str(proposed.get("customer_price", product.customer_price))))

                if selected_category is not None:
                    product.category_id = selected_category.id
                if custom_name_override is not None:
                    product.custom_name = custom_name_override
                if store_visible_override is not None:
                    product.store_visible = store_visible_override
                if description_override is not None:
                    product.description = description_override
                if duration_override is not None:
                    product.duration = duration_override
                if delivery_type_override is not None:
                    product.delivery_type = delivery_type_override

                if "availability" in proposed:
                    product.availability = bool(proposed["availability"])
                product.last_synced_at = now

            elif change.change_type == "PRODUCT_UPDATE":
                product = self._get_target_product_for_update(change)
                if product is None:
                    raise ValueError("Target official product not found for product update")

                if custom_price is not None:
                    product.customer_price = custom_price
                    product.customer_price_override_egp = custom_price

                if custom_name_override is not None:
                    product.custom_name = custom_name_override
                elif "name" in proposed and proposed["name"]:
                    product.name = str(proposed["name"])

                if selected_category is not None:
                    product.category_id = selected_category.id
                if store_visible_override is not None:
                    product.store_visible = store_visible_override
                if description_override is not None:
                    product.description = description_override
                elif "description" in proposed:
                    product.description = str(proposed["description"]) if proposed["description"] is not None else None
                if duration_override is not None:
                    product.duration = duration_override
                elif "duration" in proposed:
                    product.duration = str(proposed["duration"]) if proposed["duration"] is not None else None
                if delivery_type_override is not None:
                    product.delivery_type = delivery_type_override
                elif "delivery_type" in proposed:
                    product.delivery_type = str(proposed["delivery_type"]) if proposed["delivery_type"] is not None else None

                product.last_synced_at = now

            elif change.change_type in ("PRODUCT_DISABLE", "PRODUCT_REMOVE"):
                product = self._get_target_product_for_update(change)
                if product is not None:
                    product.is_active = False
                    if change.change_type == "PRODUCT_REMOVE":
                        product.store_visible = False
                    product.last_synced_at = now

            # Record applied overrides
            applied_overrides: dict[str, Any] = {}
            if custom_price is not None:
                applied_overrides["customer_price"] = str(custom_price)
            if custom_name_override is not None:
                applied_overrides["custom_name"] = custom_name_override
            if selected_category is not None:
                applied_overrides["category_id"] = selected_category.id
                applied_overrides["category_name"] = selected_category.name
            if store_visible_override is not None:
                applied_overrides["store_visible"] = store_visible_override
            if description_override is not None:
                applied_overrides["description"] = description_override
            if duration_override is not None:
                applied_overrides["duration"] = duration_override
            if delivery_type_override is not None:
                applied_overrides["delivery_type"] = delivery_type_override

            if applied_overrides:
                proposed["applied_overrides"] = applied_overrides
                change.proposed_data = proposed

            # Mark change approved
            change.status = "APPROVED"
            change.reviewed_at = now
            change.reviewed_by = admin_id
            change.review_note = effective_note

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
                    "applied_overrides": applied_overrides if applied_overrides else None,
                    "review_note": effective_note,
                },
            )
            self.db.add(audit)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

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

            # Check for restock transition across any catalog update (PRICE_CHANGE, PRODUCT_UPDATE, etc.)
            if change.product_id and change.change_type != "NEW_PRODUCT":
                p = self.db.get(Product, change.product_id)
                if p and p.is_active and p.store_visible:
                    is_effective_available = (
                        p.availability
                        and bds._get_product_available_quantity(p) > 0
                    )
                    if not was_effective_available and is_effective_available:
                        bds.on_stock_replenished(p)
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
