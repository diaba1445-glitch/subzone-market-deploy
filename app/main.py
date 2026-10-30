from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session
from .db import get_db

from fastapi.staticfiles import StaticFiles

from .admin.analytics import router as admin_analytics_router
from .admin.catalog_approvals import router as admin_catalog_approvals_router
from .admin.categories import router as admin_categories_router
from .admin.customers import router as admin_customers_router
from .admin.giveaways import router as admin_giveaways_router
from .admin.orders import router as admin_orders_router
from .admin.own_stock import router as admin_own_stock_router
from .admin.support_purchases import router as admin_support_purchases_router
from .admin.pricing import router as admin_pricing_router
from .admin.products import router as admin_products_router
from .admin.promotions import router as admin_promotions_router
from .admin.promocodes import router as admin_promocodes_router
from .admin.providers import router as admin_providers_router
from .admin.referrals import router as admin_referrals_router
from .admin.broadcast import router as admin_broadcast_router
from .admin.campaigns import router as admin_campaigns_router
from .admin.luck_events import router as admin_luck_events_router
from .admin.withdrawals import router as admin_withdrawals_router
from .admin.deposits import router as admin_deposits_router
from .admin.uploads import router as admin_uploads_router
from .admin.wallet_adjustments import router as admin_wallet_adjustments_router
from .admin.funding import router as admin_funding_router
from .admin_auth_api import admin_v1_router
from .customer_api import router as customer_market_router
from .api import router
from .config import get_settings
from .db import SessionLocal, create_all_tables
from .jobs import run_periodic_jobs
from .logging_config import configure_logging
from .security import RateLimiter, extract_client_ip
from .services.customer_auth import get_token_secret, verify_customer_session_token
from .services.admin_auth import bootstrap_admin_user
from .support_bot import SupportPollingWorker
from .telegram import TelegramPollingWorker, configure_bot_commands


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.auto_create_tables:
        create_all_tables()

    # Idempotently bootstrap initial admin user if configured
    if settings.admin_bootstrap_username and settings.admin_bootstrap_password:
        db = SessionLocal()
        try:
            bootstrap_admin_user(db, settings)
        except Exception:
            logging.getLogger(__name__).warning("Failed to bootstrap admin user during startup", exc_info=True)
        finally:
            db.close()

    # ---- Startup configuration sanity checks ----
    _log = logging.getLogger(__name__)
    if settings.payment_is_configured() and not settings.public_webhook_base_url:
        # BUG-06: Without a webhook URL, ALL deposits rely solely on background polling
        # (90s minimum delay) or manual customer "Check Status". Deposits cannot be
        # confirmed in real time.
        _log.warning(
            "CONFIG_WARNING: payment gateway is configured but PUBLIC_WEBHOOK_BASE_URL is not set. "
            "Deposit webhooks will NOT be registered with Sha7nawy. "
            "All deposits will rely on background polling only."
        )
    if settings.is_production() and not settings.admin_cookie_secure:
        # BUG-12: Admin session cookies sent over HTTP can be intercepted.
        _log.warning(
            "SECURITY_WARNING: app_env=production but ADMIN_COOKIE_SECURE is False. "
            "Admin session cookies will be transmitted without the Secure flag. "
            "Set ADMIN_COOKIE_SECURE=true in production."
        )
    if settings.is_production():
        # BUG-14: localhost CORS origins must not remain in production.
        _origins = settings.get_cors_allowed_origins()
        _localhost_origins = [o for o in _origins if "localhost" in o or "127.0.0.1" in o]
        if _localhost_origins:
            _log.warning(
                "SECURITY_WARNING: app_env=production but CORS_ALLOWED_ORIGINS contains localhost origins: %s. "
                "Update CORS_ALLOWED_ORIGINS to your production domain.",
                _localhost_origins,
            )
    # ---- End startup checks ----

    stop_event = asyncio.Event()
    tasks: list[asyncio.Task] = []
    telegram_worker: TelegramPollingWorker | None = None
    support_worker: SupportPollingWorker | None = None

    if settings.telegram_bot_token:
        # Bootstrap command menus & chat menu button once at startup
        try:
            await asyncio.to_thread(configure_bot_commands, settings)
        except Exception:
            logging.getLogger(__name__).warning("Failed to configure Telegram bot commands during startup", exc_info=True)

    if settings.telegram_bot_token and settings.telegram_mode == "polling":
        telegram_worker = TelegramPollingWorker(settings)
        tasks.append(asyncio.create_task(telegram_worker.run(), name="telegram-polling"))

    if (
        settings.support_enabled
        and settings.support_bot_token
        and settings.support_chat_id
        and not settings.support_standalone_worker
    ):
        try:
            support_worker = SupportPollingWorker(settings)
            tasks.append(asyncio.create_task(support_worker.run(), name="support-polling"))
            _log.info("Support bot polling worker started in FastAPI lifespan")
        except Exception:
            _log.exception("Failed to start support bot polling worker in FastAPI lifespan")

    tasks.append(asyncio.create_task(run_periodic_jobs(settings, stop_event), name="periodic-jobs"))
    app.state.background_tasks = tasks
    try:
        yield
    finally:
        stop_event.set()
        if telegram_worker:
            await telegram_worker.stop()
        if support_worker:
            await support_worker.stop()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


settings = get_settings()
app = FastAPI(title="Subzone Store Bot", version=settings.app_version, lifespan=lifespan)

# Configure CORS for the Web Admin Dashboard origin
cors_origins = settings.get_cors_allowed_origins()
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

app.include_router(router)
app.include_router(admin_v1_router)
app.include_router(admin_products_router)
app.include_router(admin_categories_router)
app.include_router(admin_pricing_router)
app.include_router(admin_orders_router)
app.include_router(admin_own_stock_router)
app.include_router(admin_support_purchases_router)
app.include_router(admin_customers_router)
app.include_router(admin_promotions_router)
app.include_router(admin_promocodes_router)
app.include_router(admin_giveaways_router)
app.include_router(admin_analytics_router)
app.include_router(admin_catalog_approvals_router)
app.include_router(admin_providers_router)
app.include_router(admin_referrals_router)
app.include_router(admin_broadcast_router)
app.include_router(admin_campaigns_router)
app.include_router(admin_luck_events_router)
from pathlib import Path
from .services.image_storage import resolve_image_asset

upload_dir = Path(settings.upload_dir)
if not upload_dir.is_absolute():
    upload_dir = Path.cwd() / upload_dir
upload_dir.mkdir(parents=True, exist_ok=True)


@app.get("/uploads/{filename:path}", summary="Serve uploaded asset with automatic persistent DB recovery")
async def get_uploaded_asset(filename: str, db: Session = Depends(get_db)):
    clean_fn = filename.lstrip("/\\")
    if ".." in clean_fn:
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        content, mime_type = resolve_image_asset(clean_fn, db=db)
        return Response(
            content=content,
            media_type=mime_type,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Asset not found")


app.include_router(admin_uploads_router)
app.include_router(admin_wallet_adjustments_router)
app.include_router(admin_funding_router)
app.include_router(admin_withdrawals_router)
app.include_router(admin_deposits_router)
app.include_router(customer_market_router)

# Tiered rate limiters: login brute-force, admin API, public, luck play (Phase 4)
# Rate limiter tiers
# - login:      strict brute-force protection for auth endpoints
# - admin:      generous quota for authenticated admin dashboard users (keyed by IP)
# - market:     per-customer quota for Telegram Mini App (keyed by customer JWT, not IP)
#               Fly.io proxy IPs (100.64.x.x) are shared across many real users — keying
#               by IP would cause false 429s when multiple users make simultaneous page loads.
# - market_ip:  secondary IP-level ceiling (fallback when no customer token is present)
# - public:     catch-all for unauthenticated non-market routes
public_rate_limiter = RateLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)
admin_api_rate_limiter = RateLimiter(settings.admin_api_rate_limit_requests, settings.admin_api_rate_limit_window_seconds)
login_rate_limiter = RateLimiter(settings.admin_login_rate_limit_requests, settings.admin_login_rate_limit_window_seconds)
market_api_rate_limiter = RateLimiter(settings.market_api_rate_limit_requests, settings.market_api_rate_limit_window_seconds)
market_ip_rate_limiter = RateLimiter(settings.market_ip_rate_limit_requests, settings.market_ip_rate_limit_window_seconds)
from .customer_api import luck_play_rate_limiter


_extract_client_ip = extract_client_ip


def _extract_customer_key(request: Request) -> str | None:
    """Return a rate-limit key derived from the customer's JWT token if present.

    Only a token with a valid signature counts as a customer identity.
    """
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        payload = verify_customer_session_token(auth[7:].strip(), get_token_secret(settings))
        # Unverified tokens get no key: otherwise random tokens mint unlimited buckets.
        if payload:
            return f"mkt:{payload.get('uid')}"
    return None


@app.middleware("http")
async def request_rate_limit(request: Request, call_next):
    # CORS preflight is exempt from all rate limiting
    if request.method == "OPTIONS":
        return await call_next(request)

    client_ip = _extract_client_ip(request)
    path = request.url.path

    # --- Tier 1: Strict brute-force protection for auth endpoints ---
    if path in {"/api/v1/admin/auth/login", "/api/v1/admin/auth/telegram/exchange", "/api/v1/market/auth/telegram"}:
        if not login_rate_limiter.allow(f"login:{client_ip}"):
            return JSONResponse(status_code=429, content={"detail": "Too many login attempts. Please wait."})

    # --- Tier 2: Generous quota for Admin API (keyed by IP) ---
    elif path.startswith("/api/v1/admin/") or path.startswith("/api/admin/"):
        if not admin_api_rate_limiter.allow(f"admin:{client_ip}"):
            return JSONResponse(status_code=429, content={"detail": "Admin rate limit exceeded"})

    # --- Static product images: a market page loads dozens at once ---
    elif path.startswith("/uploads/"):
        pass

    # --- Tier 3: Payment webhooks are signature-verified; skip rate limiting ---
    elif path in {
        "/webhooks/payment",
        "/api/webhooks/payment",
        "/api/v1/webhooks/cryptobot",
        "/webhooks/cryptobot",
    }:
        pass

    # --- Tier 4: Telegram Mini App market routes ---
    # Key by customer token (per-user), not by IP.
    # Fly.io routes many real users through a small pool of 100.64.x.x proxy IPs;
    # IP-keyed limiting here would cause legitimate users to hit 429 during any
    # simultaneous page load burst (6 parallel requests is normal on page navigation).
    elif path.startswith("/api/v1/market/"):
        customer_key = _extract_customer_key(request)
        if customer_key:
            # Authenticated customer: per-user quota (120 req/60s)
            if not market_api_rate_limiter.allow(customer_key):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please slow down."},
                )
        else:
            # Unauthenticated request to market route (e.g., initial auth call after login_rate_limiter)
            # Use IP-level ceiling to catch scrapers, but with a generous budget
            if not market_ip_rate_limiter.allow(f"mkt_ip:{client_ip}"):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests"},
                )

    # --- Tier 5: Everything else (static, health checks, unknown routes) ---
    else:
        if not public_rate_limiter.allow(client_ip):
            return JSONResponse(status_code=429, content={"detail": "Too many requests"})

    return await call_next(request)

