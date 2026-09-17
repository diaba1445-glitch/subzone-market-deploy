from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import Settings, get_settings
from ..db import get_db
from ..models import AdminUser
from ..services.image_storage import save_image_asset

router = APIRouter(prefix="/api/v1/admin/upload", tags=["Admin Uploads"])

ALLOWED_MIME_TYPES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/pjpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}


class ImageUploadResponse(BaseModel):
    url: str
    full_url: str
    filename: str
    size: int


@router.post(
    "/image",
    response_model=ImageUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload product or broadcast image file",
)
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
    settings: Settings = Depends(get_settings),
) -> ImageUploadResponse:
    """Upload an image file securely to server disk under uploads/ with UUID filename.

    - Validates MIME type against allowed image formats (PNG, JPEG, WebP, GIF, SVG).
    - Enforces maximum file size limit (10 MB).
    - Persists asset to local disk and database mirror for permanent resilience across container redeploys.
    - Returns relative path and absolute full URL for Mini App storefront and Telegram bot delivery.
    """
    content_type = (file.content_type or "").lower().strip()
    if content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported image format '{content_type or 'unknown'}'. Allowed formats: PNG, JPEG, WebP, GIF, SVG.",
        )

    # Read content into memory chunk-by-chunk to verify size safely
    max_bytes = settings.upload_max_bytes
    contents = bytearray()
    chunk_size = 1024 * 64  # 64 KB

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        contents.extend(chunk)
        if len(contents) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File exceeds maximum allowed upload size of {max_bytes // (1024 * 1024)} MB.",
            )

    if len(contents) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # Generate secure UUID filename preserving verified extension
    extension = ALLOWED_MIME_TYPES[content_type]
    filename = f"{uuid4().hex}{extension}"

    client_ip = request.client.host if request.client else None
    save_image_asset(
        filename=filename,
        contents=bytes(contents),
        content_type=content_type,
        db=db,
        admin_user_id=admin.id,
        ip_address=client_ip,
    )

    # Compute public URL
    relative_url = f"/uploads/{filename}"
    base_url = settings.admin_dashboard_url.rstrip("/") if settings.admin_dashboard_url else str(request.base_url).rstrip("/")
    full_url = f"{base_url}{relative_url}"

    return ImageUploadResponse(
        url=relative_url,
        full_url=full_url,
        filename=filename,
        size=len(contents),
    )
