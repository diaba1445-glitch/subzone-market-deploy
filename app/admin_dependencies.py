"""Admin authorization dependencies: session cookie validation, CSRF checking, and API key support."""
from __future__ import annotations

import hmac
import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .models import AdminUser
from .services.admin_auth import validate_session_token

logger = logging.getLogger(__name__)


def _extract_api_key(request: Request) -> str:
    """Extract API key from Authorization Bearer or X-Admin-Key header."""
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    admin_key_header = request.headers.get("x-admin-key") or ""
    if admin_key_header:
        return admin_key_header.strip()
    return ""


def _validate_csrf(request: Request, settings: Settings) -> None:
    """Validate CSRF on state-changing requests using Double-Submit Cookie and Origin checks."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return

    # Check Origin header if present
    origin = request.headers.get("origin")
    allowed_origins = settings.get_cors_allowed_origins()
    if origin and allowed_origins:
        clean_origin = origin.strip().rstrip("/")
        normalized_allowed = [o.strip().rstrip("/") for o in allowed_origins]
        if settings.admin_dashboard_url:
            dash_url = settings.admin_dashboard_url.strip().rstrip("/")
            if dash_url not in normalized_allowed:
                normalized_allowed.append(dash_url)
        if clean_origin not in normalized_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin request rejected",
            )

    # Double-submit cookie verification
    csrf_cookie = request.cookies.get("subzone_csrf_token")
    csrf_header = request.headers.get("x-csrf-token")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed",
        )


async def get_current_admin(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdminUser:
    """Authenticate and authorize an administrator.

    Priority:
      1. Session cookie (browser Web Admin Dashboard) + CSRF protection on mutations.
      2. ADMIN_API_KEY header (internal service-to-service automation, scripts).
    """
    # 1. Check for ADMIN_API_KEY header first (preserves backward compatibility)
    api_key = _extract_api_key(request)
    if api_key and settings.admin_api_key and hmac.compare_digest(api_key, settings.admin_api_key):
        # Service-to-service request using preserved ADMIN_API_KEY
        from .models import utc_now
        now = utc_now()
        return AdminUser(
            id=0,
            username="service_account",
            email="service@internal",
            role="superadmin",
            is_active=True,
            created_at=now,
            updated_at=now,
        )

    # 2. Check session cookie (primary) or X-Admin-Session header (fallback)
    raw_token = request.cookies.get(settings.admin_session_cookie_name)
    if not raw_token:
        header_session = request.headers.get("x-admin-session")
        if header_session:
            raw_token = header_session.strip()

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    # 3. Verify CSRF for state-changing requests when authenticated via cookie
    _validate_csrf(request, settings)

    # 4. Validate session token against database
    session_rec, admin_user = validate_session_token(db, raw_token)
    if not session_rec or not admin_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )

    if not admin_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    # Store authenticated admin on request state for audit logs
    request.state.admin_user = admin_user
    request.state.admin_session = session_rec
    return admin_user


# Reusable dependency aliases
require_admin = Annotated[AdminUser, Depends(get_current_admin)]


async def require_superadmin(
    admin: AdminUser = Depends(get_current_admin),
) -> AdminUser:
    """Ensure authenticated admin has superadmin privileges."""
    if admin.role != "superadmin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin role required",
        )
    return admin


async def require_service_account(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> AdminUser:
    """Authenticate internal service-to-service automation requests via ADMIN_API_KEY ONLY.

    Browser session cookies are strictly rejected to prevent client-side/browser ticket issuance.
    """
    if request.cookies.get(settings.admin_session_cookie_name):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session cookies cannot be used for service-to-service endpoints",
        )

    api_key = _extract_api_key(request)
    if not api_key or not settings.admin_api_key or not hmac.compare_digest(api_key, settings.admin_api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid ADMIN_API_KEY required for service-to-service authentication",
        )

    from .models import utc_now
    now = utc_now()
    return AdminUser(
        id=0,
        username="service_account",
        email="service@internal",
        role="superadmin",
        is_active=True,
        created_at=now,
        updated_at=now,
    )

