"""Admin authentication service: password hashing, session lifecycle, and bootstrap."""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import AdminSession, AdminUser, utc_now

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
        return existing

    pw_hash = hash_password(password)
    now = utc_now()
    admin = AdminUser(
        username=username,
        email=None,
        password_hash=pw_hash,
        role=settings.admin_bootstrap_role or "superadmin",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    logger.info("admin_bootstrap_created: username=%s role=%s", username, admin.role)
    return admin
