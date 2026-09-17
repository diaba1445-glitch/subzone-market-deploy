"""app/services/image_storage.py

Unified image asset storage, caching, and persistent recovery service.
Ensures uploaded assets permanently survive ephemeral container rebuilds
and redeployments on Railway/Docker by mirroring assets into AdminAuditLog.
"""
from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..models import AdminAuditLog

logger = logging.getLogger(__name__)

ASSET_ACTION = "IMAGE_ASSET_STORE"
DEFAULT_BANNER_PATH = Path("assets/default_broadcast_banner.webp")


def _detect_mime(filename: str, content: bytes) -> str:
    fn = filename.lower()
    if fn.endswith(".webp") or (content.startswith(b"RIFF") and b"WEBP" in content[:16]):
        return "image/webp"
    if fn.endswith(".png") or content.startswith(b"\x89PNG"):
        return "image/png"
    if fn.endswith(".jpg") or fn.endswith(".jpeg"):
        return "image/jpeg"
    if fn.endswith(".gif") or content.startswith(b"GIF8"):
        return "image/gif"
    return "application/octet-stream"


def save_image_asset(
    filename: str,
    contents: bytes,
    content_type: str,
    db: Session | None = None,
    admin_user_id: int | None = None,
    ip_address: str | None = None,
    upload_dir: Path | str | None = None,
) -> Path:
    """Saves an image asset to local disk and mirrors it into the database for persistence."""
    if upload_dir is None:
        settings = get_settings()
        target_dir = Path(settings.upload_dir)
    else:
        target_dir = Path(upload_dir)
    if not target_dir.is_absolute():
        target_dir = Path.cwd() / target_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    target_path = target_dir / filename
    target_path.write_bytes(contents)

    should_close_db = False
    if db is None:
        db = SessionLocal()
        should_close_db = True

    try:
        b64_content = base64.b64encode(contents).decode("ascii")
        existing = db.scalar(
            select(AdminAuditLog)
            .where(
                AdminAuditLog.action == ASSET_ACTION,
                AdminAuditLog.resource_id == filename,
            )
            .order_by(AdminAuditLog.id.desc())
            .limit(1)
        )
        if existing:
            existing.details = {
                "filename": filename,
                "data_base64": b64_content,
                "content_type": content_type,
                "size": len(contents),
            }
        else:
            log_entry = AdminAuditLog(
                admin_user_id=admin_user_id,
                action=ASSET_ACTION,
                resource_type="uploaded_file",
                resource_id=filename,
                details={
                    "filename": filename,
                    "data_base64": b64_content,
                    "content_type": content_type,
                    "size": len(contents),
                },
                ip_address=ip_address,
            )
            db.add(log_entry)
        db.commit()
    except Exception as err:
        logger.error("Failed to persist image asset %s to database: %s", filename, err)
        db.rollback()
    finally:
        if should_close_db:
            db.close()

    return target_path


def resolve_image_asset(
    filename: str,
    db: Session | None = None,
    upload_dir: Path | str | None = None,
) -> tuple[bytes, str]:
    """Resolves an image asset's bytes and MIME type.

    1. Checks local disk (fast path).
    2. If missing on disk, recovers from database (AdminAuditLog).
    3. If missing from database, recovers with the default brand banner.
    Restores the file to local disk so subsequent reads are instant.
    """
    if upload_dir is None:
        settings = get_settings()
        target_dir = Path(settings.upload_dir)
    else:
        target_dir = Path(upload_dir)
    if not target_dir.is_absolute():
        target_dir = Path.cwd() / target_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    local_path = target_dir / filename

    # 1. On disk?
    if local_path.is_file():
        try:
            content = local_path.read_bytes()
            if content:
                mime_type = _detect_mime(filename, content)
                return content, mime_type
        except Exception as e:
            logger.warning("Error reading %s from disk: %s", local_path, e)

    # 2. In database?
    should_close_db = False
    if db is None:
        db = SessionLocal()
        should_close_db = True

    try:
        log_entry = db.scalar(
            select(AdminAuditLog)
            .where(
                AdminAuditLog.action == ASSET_ACTION,
                AdminAuditLog.resource_id == filename,
            )
            .order_by(AdminAuditLog.id.desc())
            .limit(1)
        )
        if log_entry and log_entry.details and "data_base64" in log_entry.details:
            b64_str = log_entry.details["data_base64"]
            content = base64.b64decode(b64_str)
            mime_type = log_entry.details.get("content_type") or _detect_mime(filename, content)
            try:
                local_path.write_bytes(content)
            except Exception as write_err:
                logger.warning("Failed to cache rehydrated asset %s to disk: %s", filename, write_err)
            return content, mime_type
    except Exception as db_err:
        logger.error("Error recovering asset %s from DB: %s", filename, db_err)
    finally:
        if should_close_db:
            db.close()

    # 3. Fallback: default brand banner
    fallback_path = DEFAULT_BANNER_PATH
    if not fallback_path.is_file():
        fallback_path = Path.cwd() / fallback_path
    if fallback_path.is_file():
        fallback_bytes = fallback_path.read_bytes()
        mime_type = _detect_mime(fallback_path.name, fallback_bytes)
        try:
            local_path.write_bytes(fallback_bytes)
        except Exception:
            pass
        return fallback_bytes, mime_type

    raise FileNotFoundError(f"Image asset {filename} could not be resolved.")
