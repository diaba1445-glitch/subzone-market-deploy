"""Admin controls for manually managed product delivery stock."""
from __future__ import annotations

from io import BytesIO
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..db import get_db
from ..models import AdminUser, OwnStockItem, Product
from ..security import extract_client_ip
from ..services.admin_audit import log_admin_audit

router = APIRouter(prefix="/api/v1/admin/products/{product_id}/own-stock", tags=["Admin Own Stock"])

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
MAX_VALUE_LENGTH = 4000
MAX_MESSAGE_LENGTH = 4000


class OwnStockItemCreate(BaseModel):
    delivery_value: str = Field(min_length=1, max_length=MAX_VALUE_LENGTH)
    delivery_message: str | None = Field(default=None, max_length=MAX_MESSAGE_LENGTH)


class OwnStockItemSummary(BaseModel):
    id: int
    masked_value: str
    delivery_message: str | None
    status: str
    created_at: str


class OwnStockInventoryResponse(BaseModel):
    available: int
    reserved: int
    delivered: int
    total_items: int
    items: list[OwnStockItemSummary]


class OwnStockImportPreviewResponse(BaseModel):
    total_rows: int
    valid_rows: int
    error_count: int
    errors: list[dict[str, str | int]]
    can_import: bool


class OwnStockImportResponse(BaseModel):
    added: int


def _require_own_stock_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if product.fulfillment_source != "OWN_STOCK" or product.purchase_mode != "DIRECT":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Own-stock inventory is available only for direct-purchase products using own-stock fulfillment.",
        )
    return product


def _mask_value(value: str) -> str:
    trimmed = value.strip()
    if len(trimmed) <= 4:
        return "•" * len(trimmed)
    return f"••••{trimmed[-4:]}"


def _load_import_rows(contents: bytes, db: Session, product_id: int) -> tuple[list[tuple[int, str, str | None]], list[dict[str, str | int]], int]:
    try:
        workbook = load_workbook(BytesIO(contents), read_only=True, data_only=False)
    except (InvalidFileException, BadZipFile, OSError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload a valid .xlsx workbook.") from None

    worksheet = workbook.worksheets[0] if workbook.worksheets else None
    if worksheet is None:
        workbook.close()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The workbook has no worksheets.")

    header_cells = next(worksheet.iter_rows(min_row=1, max_row=1), ())
    headers = {
        str(cell.value or "").strip().lower().replace(" ", "_").replace("-", "_"): index
        for index, cell in enumerate(header_cells)
    }
    value_index = headers.get("delivery_value")
    message_index = headers.get("delivery_message")
    if value_index is None:
        workbook.close()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The first worksheet must include a delivery_value column. delivery_message is optional.",
        )

    raw_rows: list[tuple[int, str, str | None]] = []
    errors: list[dict[str, str | int]] = []
    total_rows = 0
    seen_in_file: set[str] = set()
    reported_max_row = worksheet.max_row or 1
    safe_max_row = min(reported_max_row, MAX_IMPORT_ROWS + 2)
    for row_number, row in enumerate(worksheet.iter_rows(min_row=2, max_row=safe_max_row), start=2):
        value_cell = row[value_index] if value_index < len(row) else None
        message_cell = row[message_index] if message_index is not None and message_index < len(row) else None
        value_raw = value_cell.value if value_cell is not None else None
        message_raw = message_cell.value if message_cell is not None else None
        if value_raw is None and message_raw is None:
            continue
        total_rows += 1
        if total_rows > MAX_IMPORT_ROWS:
            errors.append({"row": row_number, "error": "row_limit_exceeded"})
            break
        if value_cell is not None and value_cell.data_type == "f":
            errors.append({"row": row_number, "error": "delivery_value_must_be_plain_text"})
            continue
        if not isinstance(value_raw, str):
            errors.append({"row": row_number, "error": "delivery_value_must_be_text_to_preserve_codes"})
            continue
        value = value_raw.strip()
        if not value:
            errors.append({"row": row_number, "error": "delivery_value_is_required"})
            continue
        if len(value) > MAX_VALUE_LENGTH:
            errors.append({"row": row_number, "error": "delivery_value_too_long"})
            continue
        if message_cell is not None and message_cell.data_type == "f":
            errors.append({"row": row_number, "error": "delivery_message_must_be_plain_text"})
            continue
        if message_raw is not None and not isinstance(message_raw, str):
            errors.append({"row": row_number, "error": "delivery_message_must_be_text"})
            continue
        message = message_raw.strip() if isinstance(message_raw, str) else None
        if message and len(message) > MAX_MESSAGE_LENGTH:
            errors.append({"row": row_number, "error": "delivery_message_too_long"})
            continue
        if value in seen_in_file:
            errors.append({"row": row_number, "error": "duplicate_value_in_file"})
            continue
        seen_in_file.add(value)
        raw_rows.append((row_number, value, message or None))

    if reported_max_row > MAX_IMPORT_ROWS + 1 and not any(
        error.get("error") == "row_limit_exceeded" for error in errors
    ):
        errors.append({"row": MAX_IMPORT_ROWS + 2, "error": "row_limit_exceeded"})

    workbook.close()

    existing: set[str] = set()
    values = [value for _, value, _ in raw_rows]
    for start in range(0, len(values), 500):
        batch = values[start : start + 500]
        if batch:
            existing.update(
                db.scalars(
                    select(OwnStockItem.delivery_value).where(
                        OwnStockItem.product_id == product_id,
                        OwnStockItem.delivery_value.in_(batch),
                    )
                )
            )
    filtered_rows: list[tuple[int, str, str | None]] = []
    for row_number, value, message in raw_rows:
        if value in existing:
            errors.append({"row": row_number, "error": "duplicate_value_already_in_inventory"})
        else:
            filtered_rows.append((row_number, value, message))
    errors.sort(key=lambda entry: int(entry["row"]))
    return filtered_rows, errors, total_rows


async def _read_workbook(file: UploadFile) -> bytes:
    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload an .xlsx file.")
    contents = await file.read(MAX_IMPORT_BYTES + 1)
    if not contents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The workbook is empty.")
    if len(contents) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Workbook exceeds the 5 MB upload limit.")
    return contents


@router.get("", response_model=OwnStockInventoryResponse)
def get_own_stock_inventory(
    product_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(get_current_admin),
) -> OwnStockInventoryResponse:
    _require_own_stock_product(db, product_id)
    counts = {
        str(state): int(count)
        for state, count in db.execute(
            select(OwnStockItem.status, func.count(OwnStockItem.id))
            .where(OwnStockItem.product_id == product_id)
            .group_by(OwnStockItem.status)
        ).all()
    }
    total_items = int(
        db.scalar(select(func.count(OwnStockItem.id)).where(OwnStockItem.product_id == product_id)) or 0
    )
    items = list(
        db.scalars(
            select(OwnStockItem)
            .where(OwnStockItem.product_id == product_id)
            .order_by(
                case(
                    (OwnStockItem.status == "AVAILABLE", 0),
                    (OwnStockItem.status == "RESERVED", 1),
                    else_=2,
                ),
                OwnStockItem.created_at.desc(),
                OwnStockItem.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return OwnStockInventoryResponse(
        available=counts.get("AVAILABLE", 0),
        reserved=counts.get("RESERVED", 0),
        delivered=counts.get("DELIVERED", 0),
        total_items=total_items,
        items=[
            OwnStockItemSummary(
                id=item.id,
                masked_value=_mask_value(item.delivery_value),
                delivery_message=item.delivery_message,
                status=item.status,
                created_at=item.created_at.isoformat(),
            )
            for item in items
        ],
    )


@router.post("", response_model=OwnStockItemSummary, status_code=status.HTTP_201_CREATED)
def add_own_stock_item(
    product_id: int,
    body: OwnStockItemCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> OwnStockItemSummary:
    _require_own_stock_product(db, product_id)
    value = body.delivery_value.strip()
    if not value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Delivery value is required.")
    item = OwnStockItem(
        product_id=product_id,
        delivery_value=value,
        delivery_message=(body.delivery_message or "").strip() or None,
        created_by_admin_id=admin.id,
    )
    db.add(item)
    try:
        db.flush()
        log_admin_audit(
            db,
            action="OWN_STOCK_ITEM_ADDED",
            admin_user_id=admin.id,
            resource_type="product",
            resource_id=str(product_id),
            details={"count": 1},
            ip_address=extract_client_ip(request),
            commit=False,
        )
        db.commit()
        db.refresh(item)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This delivery value is already in the product inventory.") from None
    return OwnStockItemSummary(
        id=item.id,
        masked_value=_mask_value(item.delivery_value),
        delivery_message=item.delivery_message,
        status=item.status,
        created_at=item.created_at.isoformat(),
    )


@router.post("/import/preview", response_model=OwnStockImportPreviewResponse)
async def preview_own_stock_import(
    product_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(get_current_admin),
) -> OwnStockImportPreviewResponse:
    _require_own_stock_product(db, product_id)
    rows, errors, total_rows = _load_import_rows(await _read_workbook(file), db, product_id)
    return OwnStockImportPreviewResponse(
        total_rows=total_rows,
        valid_rows=len(rows),
        error_count=len(errors),
        errors=errors[:100],
        can_import=bool(rows) and not errors,
    )


@router.post("/import", response_model=OwnStockImportResponse, status_code=status.HTTP_201_CREATED)
async def import_own_stock_items(
    product_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> OwnStockImportResponse:
    _require_own_stock_product(db, product_id)
    rows, errors, total_rows = _load_import_rows(await _read_workbook(file), db, product_id)
    if not rows or errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"message": "Fix the workbook errors before importing. No items were added.", "total_rows": total_rows, "errors": errors[:100]},
        )
    db.add_all(
        OwnStockItem(
            product_id=product_id,
            delivery_value=value,
            delivery_message=message,
            created_by_admin_id=admin.id,
        )
        for _, value, message in rows
    )
    try:
        db.flush()
        log_admin_audit(
            db,
            action="OWN_STOCK_ITEMS_IMPORTED",
            admin_user_id=admin.id,
            resource_type="product",
            resource_id=str(product_id),
            details={"count": len(rows)},
            ip_address=extract_client_ip(request),
            commit=False,
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inventory changed while importing. No items were added; preview the workbook again.",
        ) from None
    return OwnStockImportResponse(added=len(rows))


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_own_stock_item(
    product_id: int,
    item_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> None:
    _require_own_stock_product(db, product_id)
    item = db.scalar(
        select(OwnStockItem).where(
            OwnStockItem.id == item_id,
            OwnStockItem.product_id == product_id,
        ).with_for_update()
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inventory item not found.")
    if item.status != "AVAILABLE":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only available items can be removed.")
    db.delete(item)
    log_admin_audit(
        db,
        action="OWN_STOCK_ITEM_REMOVED",
        admin_user_id=admin.id,
        resource_type="product",
        resource_id=str(product_id),
        details={"count": 1},
        ip_address=extract_client_ip(request),
        commit=False,
    )
    db.commit()


@router.get("/template")
def download_own_stock_template(
    product_id: int,
    db: Session = Depends(get_db),
    _admin: AdminUser = Depends(get_current_admin),
) -> StreamingResponse:
    _require_own_stock_product(db, product_id)
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Inventory"
    worksheet.append(["delivery_value", "delivery_message"])
    worksheet.column_dimensions["A"].width = 42
    worksheet.column_dimensions["B"].width = 64
    instructions = workbook.create_sheet("Instructions")
    instructions.append(["Use one item per row. Keep delivery values as text to preserve leading zeros."])
    instructions.append(["delivery_value is required; delivery_message is optional and overrides the product default."])
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="own-stock-product-{product_id}.xlsx"'},
    )
