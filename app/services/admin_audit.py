"""Admin audit logging service for recording security and administrative actions."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from ..models import AdminAuditLog, utc_now

logger = logging.getLogger(__name__)

# Keys that must never be recorded in audit log details
_REDACTED_KEYS = {
    "password",
    "password_hash",
    "token",
    "session_token",
    "admin_api_key",
    "secret",
    "secret_key",
    "api_key",
}


def sanitize_audit_details(details: dict[str, Any] | None) -> dict[str, Any] | None:
    """Sanitize details dict to ensure no sensitive credentials or tokens are ever persisted."""
    if details is None:
        return None
    sanitized: dict[str, Any] = {}
    for k, v in details.items():
        if k.lower() in _REDACTED_KEYS:
            sanitized[k] = "[REDACTED]"
        elif isinstance(v, dict):
            sanitized[k] = sanitize_audit_details(v)
        else:
            sanitized[k] = v
    return sanitized


def log_admin_audit(
    db: Session,
    action: str,
    admin_user_id: int | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    commit: bool = True,
) -> AdminAuditLog | None:
    """Record an admin audit log entry.

    When commit=True (default, Phase 1-4 legacy mode):
        - Calls db.commit() and db.refresh().
        - On exception: calls db.rollback(), logs warning, returns None (non-fatal).

    When commit=False (Phase 5 caller-managed atomic mode):
        - Calls db.add() and db.flush() only.
        - Does NOT commit or rollback.
        - Returns the flushed AdminAuditLog entry.
        - Re-raises any exception directly to the caller without swallowing.
    """
    clean_details = sanitize_audit_details(details)
    now = utc_now()
    log_entry = AdminAuditLog(
        admin_user_id=admin_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=clean_details,
        ip_address=ip_address,
        created_at=now,
    )
    try:
        db.add(log_entry)
        if commit:
            db.commit()
            db.refresh(log_entry)
        else:
            db.flush()
        return log_entry
    except Exception as exc:
        if commit:
            db.rollback()
            logger.warning(
                "admin_audit_log_write_failed action=%s admin_user_id=%s exc=%s",
                action,
                admin_user_id,
                exc,
            )
            return None
        raise
