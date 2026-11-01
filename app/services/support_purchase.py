from __future__ import annotations

from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Product, ResourceProduct, SupportPurchaseInquiry, User


def support_provider_availability_by_product(
    db: Session,
    products: list[Product],
) -> dict[int, bool]:
    """Return latest synced provider availability, independent of wallet balance.

    Products without a synced resource row fall back to the official catalog flag.
    """
    support_products = [product for product in products if product.purchase_mode == "SUPPORT_ASSISTED"]
    if not support_products:
        return {}

    availability = {product.id: bool(product.availability) for product in support_products}
    provider_ids = {product.provider_id for product in support_products}
    supplier_ids = {str(product.supplier_product_id) for product in support_products}
    resources = db.scalars(
        select(ResourceProduct).where(
            ResourceProduct.provider_id.in_(provider_ids),
            ResourceProduct.supplier_product_id.in_(supplier_ids),
        )
    )
    resource_by_key = {
        (resource.provider_id, str(resource.supplier_product_id)): resource
        for resource in resources
    }
    for product in support_products:
        resource = resource_by_key.get((product.provider_id, str(product.supplier_product_id)))
        if resource is not None:
            availability[product.id] = bool(resource.availability and resource.is_active)
    return availability


def support_purchase_is_available(db: Session, product: Product) -> bool:
    """Combine the admin toggle with the provider's latest synced availability."""
    provider_available = support_provider_availability_by_product(db, [product]).get(
        product.id,
        bool(product.availability),
    )
    return product.support_purchase_status == "AVAILABLE" and provider_available


def create_support_purchase_inquiry(
    db: Session,
    customer: User,
    product: Product,
    quantity: int,
    admin_note: str | None = None,
) -> SupportPurchaseInquiry:
    """Create an unpaid, tracked request for support-assisted purchasing."""
    inquiry = SupportPurchaseInquiry(
        user_id=customer.id,
        telegram_user_id=customer.telegram_user_id,
        product_id=product.id,
        product_name=product.display_name,
        quantity=quantity,
        status="NEW",
        admin_note=admin_note,
    )
    db.add(inquiry)
    db.flush()
    return inquiry


def support_purchase_url(support_username: str | None, inquiry_id: int) -> str:
    """Build a Telegram Support Bot deep link carrying the inquiry identifier."""
    handle = (support_username or "").strip().lstrip("@")
    if not handle:
        return ""
    payload = f"purchase_{inquiry_id}"
    return f"https://t.me/{handle}?{urlencode({'start': payload})}"


def purchase_inquiry_reference(inquiry_id: int) -> str:
    return f"SPI-{inquiry_id:06d}"
