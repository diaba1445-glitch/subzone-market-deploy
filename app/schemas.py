from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ProductPriceUpdate(BaseModel):
    price: Decimal = Field(gt=0)


class ProductActiveUpdate(BaseModel):
    is_active: bool


class ProductAdminUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category_id: int | None = None
    price: Decimal | None = Field(default=None, gt=0)
    markup_type: str | None = None
    markup_value: Decimal | None = Field(default=None, ge=0)
    payment_fee_percent: Decimal | None = Field(default=None, ge=0)
    risk_reserve: Decimal | None = Field(default=None, ge=0)
    minimum_profit: Decimal | None = Field(default=None, ge=0)


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_product_id: str
    name: str
    custom_name: str | None = None
    display_name: str | None = None
    description: str | None
    category_id: int | None
    customer_price: Decimal
    currency: str
    availability: bool
    duration: str | None
    delivery_type: str | None
    is_active: bool
    last_synced_at: datetime | None


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_order_id: str
    user_id: int
    product_id: int
    quantity: int
    status: str
    customer_amount: Decimal
    currency: str
    created_at: datetime
    updated_at: datetime
    failure_reason: str | None


class CatalogChangeActionRequest(BaseModel):
    note: str | None = None


class CatalogChangeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_id: int
    product_id: int | None = None
    supplier_product_id: str
    change_type: str
    status: str
    current_data: dict
    proposed_data: dict
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None = None
    reviewed_by: int | None = None
    review_note: str | None = None

