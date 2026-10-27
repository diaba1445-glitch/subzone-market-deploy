"""app/services/customer_auth.py

Cryptographic authentication and session management for the SubZone Telegram Mini App.
Validates Telegram WebApp initData HMAC-SHA256 signatures and manages customer sessions.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
from typing import Any

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..db import get_db
from ..models import User
from .orders import OrderService

logger = logging.getLogger(__name__)


def validate_telegram_init_data(
    init_data: str,
    bot_token: str,
    max_age_seconds: int = 86400,
) -> dict[str, Any] | None:
    """Validate Telegram WebApp initData string using HMAC-SHA256.

    Reference: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    1. Parse query string into key-value pairs.
    2. Extract and remove the `hash` parameter.
    3. Sort remaining pairs alphabetically: "key=value" joined by "\\n".
    4. Compute secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token).
    5. Compute signature = HMAC_SHA256(key=secret_key, msg=data_check_string).
    6. Compare signature with provided hash using constant-time comparison.
    7. Validate auth_date timestamp freshness against max_age_seconds.
    """
    if not init_data or not bot_token:
        return None

    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None

        # Build data check string: sorted alphabetically
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))

        # Secret key is HMAC-SHA256 of bot_token with key b"WebAppData"
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()

        # Calculate expected hash
        calculated_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash.lower(), received_hash.lower()):
            logger.warning("telegram_init_data_invalid_signature")
            return None

        # Check timestamp freshness if auth_date is present
        auth_date = parsed.get("auth_date")
        if auth_date:
            try:
                auth_timestamp = int(auth_date)
                if time.time() - auth_timestamp > max_age_seconds:
                    logger.warning("telegram_init_data_expired: age=%s", time.time() - auth_timestamp)
                    return None
            except ValueError:
                return None

        # Parse user payload if present
        user_raw = parsed.get("user")
        if user_raw:
            try:
                parsed["user"] = json.loads(user_raw)
            except json.JSONDecodeError:
                logger.warning("telegram_init_data_invalid_user_json")
                return None

        return parsed
    except Exception as exc:
        logger.warning("telegram_init_data_validation_failed: %s", exc)
        return None


def create_customer_session_token(
    telegram_user_id: int,
    user_id: int,
    secret_key: str,
    ttl_seconds: int = 86400 * 7,
) -> str:
    """Generate a signed, tamper-evident customer session token."""
    payload = {
        "tg_id": telegram_user_id,
        "uid": user_id,
        "exp": int(time.time()) + ttl_seconds,
    }
    raw_payload = json.dumps(payload, separators=(",", ":"))
    b64_payload = urllib.parse.quote_plus(raw_payload)
    sig = hmac.new(secret_key.encode("utf-8"), b64_payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64_payload}.{sig}"


def verify_customer_session_token(
    token: str,
    secret_key: str,
) -> dict[str, Any] | None:
    """Verify and decode a customer session token."""
    if not token or "." not in token:
        return None
    try:
        b64_payload, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(secret_key.encode("utf-8"), b64_payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        raw_payload = urllib.parse.unquote_plus(b64_payload)
        payload = json.loads(raw_payload)
        if int(payload.get("exp", 0)) < time.time():
            return None
        return payload
    except Exception:
        return None


def get_token_secret(settings: Settings) -> str:
    """Resolve secret key for customer session tokens.

    Priority:
      1. TELEGRAM_MINIAPP_JWT_SECRET   (dedicated, recommended)
      2. TELEGRAM_BOT_TOKEN            (acceptable fallback — token is already secret)
      3. Raise in production; warn+use insecure default in development only.
    """
    secret = settings.telegram_miniapp_jwt_secret or settings.telegram_bot_token
    if not secret:
        if settings.is_production():
            raise RuntimeError(
                "TELEGRAM_MINIAPP_JWT_SECRET or TELEGRAM_BOT_TOKEN must be configured "
                "in production. Customer session signing has no valid secret."
            )
        logger.critical(
            "SECURITY: No TELEGRAM_MINIAPP_JWT_SECRET or TELEGRAM_BOT_TOKEN set. "
            "Using an insecure hardcoded secret — DO NOT use in production."
        )
        return "subzone_miniapp_default_secret__dev_only"
    return secret


def get_current_customer(
    authorization: str | None = Header(default=None),
    x_telegram_init_data: str | None = Header(default=None),
    x_dev_telegram_user_id: str | None = Header(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Dependency that resolves and verifies the current customer from Telegram authentication.

    Tries in order:
    1. Authorization: Bearer <session_token>
    2. X-Telegram-Init-Data header
    3. X-Dev-Telegram-User-Id header (only when auto_create_tables/debug/local is enabled)
    """
    secret = get_token_secret(settings)

    # 1. Bearer session token
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        payload = verify_customer_session_token(token, secret)
        if payload:
            user = db.scalar(select(User).where(User.telegram_user_id == payload["tg_id"]))
            if user:
                return user

    # 2. X-Telegram-Init-Data header
    if x_telegram_init_data and settings.telegram_bot_token:
        verified = validate_telegram_init_data(x_telegram_init_data, settings.telegram_bot_token)
        if verified and isinstance(verified.get("user"), dict):
            u_dict = verified["user"]
            tg_id = u_dict.get("id")
            if tg_id:
                order_svc = OrderService(db, settings)
                user = order_svc.upsert_user(
                    telegram_user_id=int(tg_id),
                    username=u_dict.get("username"),
                    first_name=u_dict.get("first_name"),
                    last_name=u_dict.get("last_name"),
                    language_code=u_dict.get("language_code"),
                )
                return user

    # 3. Development / Test mock bypass (only if bot token not set or non-prod)
    if (
        x_dev_telegram_user_id
        and not settings.is_production()
        and (not settings.telegram_bot_token or settings.auto_create_tables)
    ):
        try:
            tg_id = int(x_dev_telegram_user_id)
            user = db.scalar(select(User).where(User.telegram_user_id == tg_id))
            if not user:
                order_svc = OrderService(db, settings)
                user = order_svc.upsert_user(
                    telegram_user_id=tg_id,
                    username="dev_customer",
                    first_name="Dev",
                    last_name="Customer",
                    language_code="ar",
                )
            return user
        except ValueError:
            pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Telegram customer authentication required",
    )


def get_optional_customer(
    authorization: str | None = Header(default=None),
    x_telegram_init_data: str | None = Header(default=None),
    x_dev_telegram_user_id: str | None = Header(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User | None:
    """Optional customer resolution (returns None if unauthenticated, does not raise 401)."""
    try:
        return get_current_customer(
            authorization=authorization,
            x_telegram_init_data=x_telegram_init_data,
            x_dev_telegram_user_id=x_dev_telegram_user_id,
            db=db,
            settings=settings,
        )
    except HTTPException:
        return None
