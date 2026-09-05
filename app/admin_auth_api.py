"""Admin authentication API endpoints: login, logout, me, and CSRF token initialization."""
from __future__ import annotations

import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin_dependencies import get_current_admin, require_service_account
from .config import Settings, get_settings
from .db import get_db
from .models import AdminUser
from .schemas import (
    AdminLoginRequest,
    AdminLogoutResponse,
    AdminUserResponse,
    CSRFTokenResponse,
    TelegramTicketCreateRequest,
    TelegramTicketCreateResponse,
    TelegramTicketExchangeRequest,
)
from .services.admin_audit import log_admin_audit
from .services.admin_auth import (
    create_session,
    create_telegram_login_ticket,
    exchange_telegram_login_ticket,
    invalidate_session,
    verify_password,
)

logger = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/auth", tags=["Admin Auth"])


@auth_router.post("/login", response_model=AdminUserResponse)
def admin_login(
    req: AdminLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdminUserResponse:
    """Authenticate an administrator and establish a secure browser session."""
    ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")

    # Look up admin user by username (case-insensitive)
    clean_username = req.username.strip()
    admin_user = db.scalar(
        select(AdminUser).where(func.lower(AdminUser.username) == clean_username.lower())
    )

    if admin_user is None or not verify_password(req.password, admin_user.password_hash):
        log_admin_audit(
            db=db,
            action="ADMIN_LOGIN_FAILURE",
            admin_user_id=admin_user.id if admin_user else None,
            resource_type="auth",
            resource_id=clean_username,
            details={"username": clean_username, "reason": "invalid_credentials"},
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if not admin_user.is_active:
        log_admin_audit(
            db=db,
            action="ADMIN_LOGIN_FAILURE",
            admin_user_id=admin_user.id,
            resource_type="auth",
            resource_id=clean_username,
            details={"username": clean_username, "reason": "account_deactivated"},
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    # Create server-side session and raw token for cookie
    session_rec, raw_token = create_session(
        db=db,
        admin_user=admin_user,
        ip_address=ip,
        user_agent=user_agent,
        max_age_seconds=settings.admin_session_max_age_seconds,
    )

    # Generate CSRF token for Double-Submit Cookie pattern
    csrf_token = secrets.token_urlsafe(32)

    # Set HttpOnly session cookie
    response.set_cookie(
        key=settings.admin_session_cookie_name,
        value=raw_token,
        max_age=settings.admin_session_max_age_seconds,
        httponly=True,
        secure=settings.admin_cookie_secure,
        samesite=settings.admin_cookie_samesite,
        domain=settings.admin_cookie_domain or None,
        path="/",
    )

    # Set readable CSRF cookie for client JavaScript to supply in X-CSRF-Token header
    response.set_cookie(
        key="subzone_csrf_token",
        value=csrf_token,
        max_age=settings.admin_session_max_age_seconds,
        httponly=False,
        secure=settings.admin_cookie_secure,
        samesite=settings.admin_cookie_samesite,
        domain=settings.admin_cookie_domain or None,
        path="/",
    )

    log_admin_audit(
        db=db,
        action="ADMIN_LOGIN_SUCCESS",
        admin_user_id=admin_user.id,
        resource_type="auth",
        resource_id=str(admin_user.id),
        details={"username": admin_user.username, "session_id": session_rec.id},
        ip_address=ip,
    )

    return AdminUserResponse.model_validate(admin_user)


@auth_router.post("/logout", response_model=AdminLogoutResponse)
def admin_logout(
    request: Request,
    response: Response,
    current_admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdminLogoutResponse:
    """Terminate the current admin session and clear authentication cookies."""
    ip = request.client.host if request.client else "unknown"
    raw_token = request.cookies.get(settings.admin_session_cookie_name)

    if raw_token:
        invalidate_session(db, raw_token)


    # Clear authentication cookies
    response.delete_cookie(
        key=settings.admin_session_cookie_name,
        path="/",
        domain=settings.admin_cookie_domain or None,
    )
    response.delete_cookie(
        key="subzone_csrf_token",
        path="/",
        domain=settings.admin_cookie_domain or None,
    )

    log_admin_audit(
        db=db,
        action="ADMIN_LOGOUT",
        admin_user_id=current_admin.id,
        resource_type="auth",
        details={"username": current_admin.username},
        ip_address=ip,
    )

    return AdminLogoutResponse()



@auth_router.get("/me", response_model=AdminUserResponse)
def admin_me(
    current_admin: AdminUser = Depends(get_current_admin),
) -> AdminUserResponse:
    """Return sanitized profile information for the currently authenticated administrator."""
    return AdminUserResponse.model_validate(current_admin)


@auth_router.get("/csrf", response_model=CSRFTokenResponse)
def get_csrf_token(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> CSRFTokenResponse:
    """Return a CSRF token and ensure the CSRF cookie is set."""
    token = request.cookies.get("subzone_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            key="subzone_csrf_token",
            value=token,
            max_age=settings.admin_session_max_age_seconds,
            httponly=False,
            secure=settings.admin_cookie_secure,
            samesite=settings.admin_cookie_samesite,
            domain=settings.admin_cookie_domain or None,
            path="/",
        )
    return CSRFTokenResponse(csrf_token=token)


@auth_router.post("/telegram/ticket", response_model=TelegramTicketCreateResponse)
def create_telegram_auth_ticket(
    req: TelegramTicketCreateRequest,
    request: Request,
    _service_account: AdminUser = Depends(require_service_account),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TelegramTicketCreateResponse:
    """Issue a short-lived single-use login ticket for an authorized Telegram admin.

    SECURITY INVARIANT:
      Strictly service-to-service internal endpoint requiring ADMIN_API_KEY.
      Browser AdminSession cookies are strictly rejected.
    """
    ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")

    try:
        ticket_rec, raw_ticket, dashboard_login_url = create_telegram_login_ticket(
            db=db,
            telegram_user_id=req.telegram_user_id,
            settings=settings,
            ip_address=ip,
            user_agent=user_agent,
        )
    except PermissionError as exc:
        log_admin_audit(
            db=db,
            action="admin.telegram.ticket.rejected",
            admin_user_id=None,
            resource_type="auth",
            resource_id=str(req.telegram_user_id),
            details={"reason": str(exc), "telegram_user_id": req.telegram_user_id},
            ip_address=ip,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )

    log_admin_audit(
        db=db,
        action="admin.telegram.ticket.created",
        admin_user_id=ticket_rec.admin_user_id,
        resource_type="auth",
        resource_id=str(ticket_rec.id),
        details={"telegram_user_id": req.telegram_user_id},
        ip_address=ip,
    )

    return TelegramTicketCreateResponse(
        ticket=raw_ticket,
        expires_at=ticket_rec.expires_at,
        expires_in_seconds=settings.telegram_login_ticket_ttl_seconds,
        dashboard_login_url=dashboard_login_url,
    )


@auth_router.post("/telegram/exchange", response_model=AdminUserResponse)
def exchange_telegram_auth_ticket(
    req: TelegramTicketExchangeRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdminUserResponse:
    """Exchange a short-lived single-use Telegram login ticket for a normal AdminSession."""
    ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent")

    try:
        session_rec, raw_session_token, admin_user = exchange_telegram_login_ticket(
            db=db,
            raw_ticket=req.ticket,
            settings=settings,
            ip_address=ip,
            user_agent=user_agent,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or already used login ticket",
        )

    # Set normal HttpOnly session cookie
    response.set_cookie(
        key=settings.admin_session_cookie_name,
        value=raw_session_token,
        max_age=settings.admin_session_max_age_seconds,
        httponly=True,
        secure=settings.admin_cookie_secure,
        samesite=settings.admin_cookie_samesite,
        domain=settings.admin_cookie_domain or None,
        path="/",
    )

    # Generate and set normal CSRF token cookie for Double-Submit Cookie pattern
    csrf_token = secrets.token_urlsafe(32)
    response.set_cookie(
        key="subzone_csrf_token",
        value=csrf_token,
        max_age=settings.admin_session_max_age_seconds,
        httponly=False,
        secure=settings.admin_cookie_secure,
        samesite=settings.admin_cookie_samesite,
        domain=settings.admin_cookie_domain or None,
        path="/",
    )

    return AdminUserResponse.model_validate(admin_user)


# Base router for /api/v1/admin
admin_v1_router = APIRouter(prefix="/api/v1/admin")
admin_v1_router.include_router(auth_router)

