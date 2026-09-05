"""Admin authentication service: password hashing, session lifecycle, and bootstrap."""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AdminSession, AdminTelegramLoginTicket, AdminUser, utc_now

logger = logging.getLogger(__name__)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt with a random salt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def hash_session_token(token: str) -> str:
    """Compute SHA-256 hash of a raw session token for secure database storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(
    db: Session,
    admin_user: AdminUser,
    ip_address: str | None = None,
    user_agent: str | None = None,
    max_age_seconds: int = 604800,
) -> tuple[AdminSession, str]:
    """Create a new server-side session for an admin user.

    Returns:
        (AdminSession, raw_token_string)
        The raw token is returned to be set in the client's HttpOnly cookie.
        Only the SHA-256 digest is persisted in the database.
    """
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)
    now = utc_now()
    expires_at = now + timedelta(seconds=max_age_seconds)

    session_rec = AdminSession(
        session_token_hash=token_hash,
        admin_user_id=admin_user.id,
        created_at=now,
        expires_at=expires_at,
        last_seen_at=now,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.add(session_rec)
    admin_user.last_login_at = now
    db.commit()
    db.refresh(session_rec)
    return session_rec, raw_token


def validate_session_token(db: Session, raw_token: str) -> tuple[AdminSession | None, AdminUser | None]:
    """Validate a raw session token from a cookie.

    Verifies the session exists, has not expired, and belongs to an active user.
    Updates last_seen_at timestamp on active sessions.
    """
    if not raw_token:
        return None, None

    token_hash = hash_session_token(raw_token)
    now = utc_now()

    session_rec = db.scalar(
        select(AdminSession).where(AdminSession.session_token_hash == token_hash)
    )
    if session_rec is None:
        return None, None

    exp = session_rec.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if exp <= now:
        return None, None


    admin_user = db.get(AdminUser, session_rec.admin_user_id)
    if admin_user is None:
        return None, None

    # Update last seen timestamp
    session_rec.last_seen_at = now
    try:
        db.commit()
    except Exception:
        db.rollback()

    return session_rec, admin_user


def invalidate_session(db: Session, raw_token: str) -> bool:
    """Invalidate a session by deleting it from the database."""
    if not raw_token:
        return False
    token_hash = hash_session_token(raw_token)
    session_rec = db.scalar(select(AdminSession).where(AdminSession.session_token_hash == token_hash))
    if session_rec is not None:
        db.delete(session_rec)
        db.commit()
        return True
    return False


def invalidate_all_admin_sessions(db: Session, admin_user_id: int) -> int:
    """Invalidate all active sessions for a specific admin user."""
    sessions = list(db.scalars(select(AdminSession).where(AdminSession.admin_user_id == admin_user_id)))
    count = len(sessions)
    for s in sessions:
        db.delete(s)
    if count > 0:
        db.commit()
    return count


def bootstrap_admin_user(db: Session, settings: Settings) -> AdminUser | None:
    """Idempotently bootstrap the initial admin user if configured in settings.

    Never overwrites existing admin users. Never logs passwords.
    """
    username = settings.admin_bootstrap_username.strip()
    password = settings.admin_bootstrap_password
    if not username or not password:
        return None

    existing = db.scalar(select(AdminUser).where(AdminUser.username == username))
    if existing is not None:
        logger.info("admin_bootstrap_exists: username=%s", username)
        # Populate telegram_user_id if not yet bound and exactly one or primary admin Telegram ID is configured
        if existing.telegram_user_id is None and settings.admin_telegram_ids:
            raw_ids = settings.admin_telegram_ids
            if isinstance(raw_ids, (list, tuple)) and len(raw_ids) > 0 and isinstance(raw_ids[0], int):
                # Verify no other AdminUser is already bound to this Telegram ID
                other = db.scalar(select(AdminUser).where(AdminUser.telegram_user_id == raw_ids[0]))
                if other is None:
                    existing.telegram_user_id = raw_ids[0]
                    db.commit()
                    logger.info("admin_bootstrap_mapped_telegram: username=%s telegram_user_id=%s", username, raw_ids[0])
        return existing

    pw_hash = hash_password(password)
    now = utc_now()
    primary_tg_id: int | None = None
    if settings.admin_telegram_ids and isinstance(settings.admin_telegram_ids, (list, tuple)) and len(settings.admin_telegram_ids) > 0:
        if isinstance(settings.admin_telegram_ids[0], int):
            primary_tg_id = settings.admin_telegram_ids[0]

    admin = AdminUser(
        username=username,
        email=None,
        password_hash=pw_hash,
        role=settings.admin_bootstrap_role or "superadmin",
        is_active=True,
        telegram_user_id=primary_tg_id,
        created_at=now,
        updated_at=now,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    logger.info("admin_bootstrap_created: username=%s role=%s telegram_user_id=%s", username, admin.role, admin.telegram_user_id)
    return admin


# ---------------------------------------------------------------------------
# Telegram One-Click Login Ticket Services
# ---------------------------------------------------------------------------


def hash_telegram_ticket(raw_ticket: str) -> str:
    """Compute SHA-256 digest of a raw Telegram one-time login ticket."""
    return hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()


def is_authorized_telegram_admin(telegram_user_id: int, settings: Settings) -> bool:
    """Verify whether a Telegram user ID is present in configured admin Telegram IDs."""
    raw_ids = settings.admin_telegram_ids or []
    if isinstance(raw_ids, str):
        admin_ids = [int(x.strip()) for x in raw_ids.split(",") if x.strip().lstrip("-").isdigit()]
    elif isinstance(raw_ids, (list, set, tuple)):
        admin_ids = [int(x) for x in raw_ids if str(x).strip().lstrip("-").isdigit()]
    else:
        admin_ids = []
    return telegram_user_id in admin_ids


def get_admin_user_for_telegram_id(db: Session, telegram_user_id: int) -> AdminUser | None:
    """Deterministically resolve the AdminUser mapped to a specific Telegram user ID.

    Never falls back to guessing, first admin, or arbitrary active users.
    """
    return db.scalar(
        select(AdminUser).where(
            AdminUser.telegram_user_id == telegram_user_id,
            AdminUser.is_active.is_(True),
        )
    )


def create_telegram_login_ticket(
    db: Session,
    telegram_user_id: int,
    settings: Settings,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[AdminTelegramLoginTicket, str, str]:
    """Create a short-lived, single-use login ticket for an authorized Telegram admin.

    Requirements:
      1. Telegram ID must be authorized in settings.admin_telegram_ids.
      2. Deterministically mapped to an active AdminUser.
      3. 256 bits of cryptographic entropy (secrets.token_urlsafe(32)).
      4. Only SHA-256 hash persisted in PostgreSQL.
      5. Generates dashboard URL with URL fragment: #ticket=<RAW_TICKET>.

    Returns:
      (AdminTelegramLoginTicket, raw_ticket, dashboard_login_url)
    """
    if not is_authorized_telegram_admin(telegram_user_id, settings):
        raise PermissionError("Telegram user is not an authorized administrator")

    admin_user = get_admin_user_for_telegram_id(db, telegram_user_id)
    if admin_user is None:
        raise PermissionError("No active administrator account mapped to this Telegram user")

    raw_ticket = secrets.token_urlsafe(32)
    ticket_hash = hash_telegram_ticket(raw_ticket)
    now = utc_now()
    ttl = settings.telegram_login_ticket_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)

    ticket_rec = AdminTelegramLoginTicket(
        ticket_hash=ticket_hash,
        telegram_user_id=telegram_user_id,
        admin_user_id=admin_user.id,
        created_at=now,
        expires_at=expires_at,
        used_at=None,
    )
    db.add(ticket_rec)
    db.commit()
    db.refresh(ticket_rec)

    base_url = settings.admin_dashboard_url.rstrip("/")
    dashboard_login_url = f"{base_url}/telegram-auth#ticket={raw_ticket}"
    return ticket_rec, raw_ticket, dashboard_login_url


def exchange_telegram_login_ticket(
    db: Session,
    raw_ticket: str,
    settings: Settings,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[AdminSession, str, AdminUser]:
    """Atomically exchange a single-use login ticket for a normal AdminSession.

    Re-checks:
      1. Ticket exists and is unconsumed and not expired (atomic update).
      2. Associated Telegram ID is still authorized in settings.
      3. Associated AdminUser exists and is active.
      4. AdminUser deterministic mapping matches.

    Returns:
      (AdminSession, raw_session_token, AdminUser)
    """
    from .admin_audit import log_admin_audit

    if not raw_ticket or not raw_ticket.strip():
        raise ValueError("Invalid ticket")

    ticket_hash = hash_telegram_ticket(raw_ticket.strip())
    now = utc_now()

    # Concurrency-safe atomic claim: exactly one transaction can update used_at from NULL
    stmt = (
        update(AdminTelegramLoginTicket)
        .where(
            AdminTelegramLoginTicket.ticket_hash == ticket_hash,
            AdminTelegramLoginTicket.used_at.is_(None),
        )
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    res = db.execute(stmt)
    db.commit()

    if res.rowcount == 0:
        # Atomic claim failed: check why to provide safe audit log without revealing details to client
        existing = db.scalar(
            select(AdminTelegramLoginTicket).where(AdminTelegramLoginTicket.ticket_hash == ticket_hash)
        )
        if existing is None:
            reason = "ticket_not_found"
        else:
            reason = "ticket_already_used"

        log_admin_audit(
            db=db,
            action="admin.login.telegram.failure",
            admin_user_id=existing.admin_user_id if existing else None,
            resource_type="auth",
            resource_id=str(existing.telegram_user_id) if existing else None,
            details={"auth_method": "telegram_ticket", "reason": reason},
            ip_address=ip_address,
        )
        raise ValueError(f"Ticket cannot be exchanged: {reason}")

    # Ticket was successfully claimed atomically! Now load ticket record
    ticket = db.scalar(
        select(AdminTelegramLoginTicket).where(AdminTelegramLoginTicket.ticket_hash == ticket_hash)
    )
    if ticket is None:
        raise ValueError("Ticket not found after claim")

    exp = ticket.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if exp <= now:
        log_admin_audit(
            db=db,
            action="admin.login.telegram.failure",
            admin_user_id=ticket.admin_user_id,
            resource_type="auth",
            resource_id=str(ticket.telegram_user_id),
            details={"auth_method": "telegram_ticket", "reason": "ticket_expired"},
            ip_address=ip_address,
        )
        raise ValueError("Ticket cannot be exchanged: ticket_expired")

    # Re-verify Telegram authorization
    if not is_authorized_telegram_admin(ticket.telegram_user_id, settings):
        log_admin_audit(
            db=db,
            action="admin.login.telegram.failure",
            admin_user_id=ticket.admin_user_id,
            resource_type="auth",
            resource_id=str(ticket.telegram_user_id),
            details={"auth_method": "telegram_ticket", "reason": "telegram_admin_revoked"},
            ip_address=ip_address,
        )
        raise PermissionError("Telegram administrator authorization has been revoked")

    # Re-verify AdminUser exists and is active
    admin_user = db.get(AdminUser, ticket.admin_user_id)
    if admin_user is None or not admin_user.is_active:
        log_admin_audit(
            db=db,
            action="admin.login.telegram.failure",
            admin_user_id=ticket.admin_user_id,
            resource_type="auth",
            resource_id=str(ticket.telegram_user_id),
            details={"auth_method": "telegram_ticket", "reason": "admin_account_inactive"},
            ip_address=ip_address,
        )
        raise PermissionError("Admin user account is inactive or not found")

    # Verify deterministic mapping integrity
    if admin_user.telegram_user_id != ticket.telegram_user_id:
        log_admin_audit(
            db=db,
            action="admin.login.telegram.failure",
            admin_user_id=ticket.admin_user_id,
            resource_type="auth",
            resource_id=str(ticket.telegram_user_id),
            details={"auth_method": "telegram_ticket", "reason": "telegram_id_mismatch"},
            ip_address=ip_address,
        )
        raise PermissionError("Admin account is not bound to this Telegram user")

    # Create normal AdminSession
    session_rec, raw_token = create_session(
        db=db,
        admin_user=admin_user,
        ip_address=ip_address,
        user_agent=user_agent,
        max_age_seconds=settings.admin_session_max_age_seconds,
    )

    log_admin_audit(
        db=db,
        action="admin.login.telegram",
        admin_user_id=admin_user.id,
        resource_type="auth",
        resource_id=str(admin_user.id),
        details={
            "auth_method": "telegram_ticket",
            "telegram_user_id": ticket.telegram_user_id,
            "session_id": session_rec.id,
        },
        ip_address=ip_address,
    )

    return session_rec, raw_token, admin_user

