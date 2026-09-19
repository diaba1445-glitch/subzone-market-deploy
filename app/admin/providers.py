from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..admin_dependencies import get_current_admin
from ..config import get_settings
from ..db import get_db
from ..models import AdminUser, CatalogChange, Product, Provider
from ..pricing import money
from ..providers.registry import get_supplier_provider
from ..schemas import AdminProviderResponse, AdminProviderWallet, AdminProviderWalletsResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/providers", tags=["Admin Providers"])

# In-memory thread-safe cache for provider balances to prevent rate-limiting supplier APIs
_wallets_cache: dict[str, Any] = {"response": None, "timestamp": 0.0}
_wallets_lock = threading.Lock()
WALLET_CACHE_TTL_SECONDS = 30


@router.get("", response_model=list[AdminProviderResponse], summary="List all providers with product and pending change counts")
def list_providers(
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> list[AdminProviderResponse]:
    """Return all active supplier providers with aggregate counts."""
    providers = list(db.scalars(select(Provider).order_by(Provider.id.asc())))
    results: list[AdminProviderResponse] = []

    for prov in providers:
        prod_count = db.scalar(
            select(func.count()).select_from(Product).where(Product.provider_id == prov.id)
        ) or 0
        pending_count = db.scalar(
            select(func.count())
            .select_from(CatalogChange)
            .where(CatalogChange.provider_id == prov.id, CatalogChange.status == "PENDING")
        ) or 0

        results.append(
            AdminProviderResponse(
                id=prov.id,
                slug=prov.slug,
                name=prov.name,
                is_active=prov.is_active,
                product_count=prod_count,
                pending_changes_count=pending_count,
            )
        )

    return results


@router.get(
    "/wallets",
    response_model=AdminProviderWalletsResponse,
    summary="Fetch live wallet balances for all active resource bots",
)
def get_provider_wallets(
    force_refresh: bool = Query(default=False, description="Bypass cache and query live supplier APIs"),
    db: Session = Depends(get_db),
    admin: AdminUser = Depends(get_current_admin),
) -> AdminProviderWalletsResponse:
    """Return real-time wallet balances from supplier resource bots (InsightX & Reseller).

    Caches results in-memory for 30 seconds unless force_refresh=True.
    Gracefully handles partial supplier failures without crashing the admin panel.
    """
    now_ts = time.time()
    now = datetime.now(UTC)

    if not force_refresh:
        with _wallets_lock:
            cached_resp = _wallets_cache.get("response")
            cached_ts = _wallets_cache.get("timestamp", 0.0)
            if cached_resp is not None and (now_ts - cached_ts) < WALLET_CACHE_TTL_SECONDS:
                return cached_resp

    settings = get_settings()
    providers = list(
        db.scalars(
            select(Provider).where(Provider.is_active.is_(True)).order_by(Provider.id.asc())
        )
    )
    wallets: list[AdminProviderWallet] = []

    for prov in providers:
        # Determine exchange rate to EGP if configured
        rate_to_egp: Decimal | None = None
        default_currency = "USDT" if prov.slug in ("insightx", "prodseller") else "USD"

        if prov.slug == "insightx":
            is_configured = settings.supplier_is_configured()
            if settings.insightx_usdt_to_customer_rate > 0:
                rate_to_egp = Decimal(str(settings.insightx_usdt_to_customer_rate))
        elif prov.slug == "reseller":
            is_configured = settings.reseller_is_configured()
            if settings.reseller_api_unit_price_egp_rate > 0:
                rate_to_egp = Decimal(str(settings.reseller_api_unit_price_egp_rate))
        elif prov.slug in ("prodseller", "proseller"):
            is_configured = settings.prodseller_is_configured()
            if settings.prodseller_usdt_to_customer_rate > 0:
                rate_to_egp = Decimal(str(settings.prodseller_usdt_to_customer_rate))
            elif settings.insightx_usdt_to_customer_rate > 0:
                rate_to_egp = Decimal(str(settings.insightx_usdt_to_customer_rate))
        else:
            is_configured = True

        if not is_configured:
            wallets.append(
                AdminProviderWallet(
                    provider_id=prov.id,
                    slug=prov.slug,
                    name=prov.name,
                    is_active=prov.is_active,
                    configured=False,
                    status="unconfigured",
                    balance=None,
                    currency=default_currency,
                    balance_egp=None,
                    rate_to_egp=rate_to_egp,
                    error_message="Provider API keys not configured in environment",
                    updated_at=now,
                )
            )
            continue

        # Attempt to get provider instance
        try:
            supplier = get_supplier_provider(prov, settings)
        except Exception as exc:
            wallets.append(
                AdminProviderWallet(
                    provider_id=prov.id,
                    slug=prov.slug,
                    name=prov.name,
                    is_active=prov.is_active,
                    configured=False,
                    status="unconfigured",
                    balance=None,
                    currency=default_currency,
                    balance_egp=None,
                    rate_to_egp=rate_to_egp,
                    error_message=str(exc),
                    updated_at=now,
                )
            )
            continue

        # Fetch balance from supplier API
        try:
            balance_info = supplier.get_balance()
            raw_bal = (
                balance_info.get("balance")
                or balance_info.get("balance_usdt")
                or balance_info.get("amount")
            )
            if raw_bal is None:
                raise ValueError("Provider response missing balance field")
            bal_dec = money(Decimal(str(raw_bal)))

            # Normalize currency display
            if prov.slug in ("insightx", "prodseller"):
                currency = "USDT"
            elif prov.slug == "reseller":
                currency = "USD"
            else:
                currency = str(balance_info.get("currency") or "USD")

            balance_egp = money(bal_dec * rate_to_egp) if rate_to_egp is not None else None

            wallets.append(
                AdminProviderWallet(
                    provider_id=prov.id,
                    slug=prov.slug,
                    name=prov.name,
                    is_active=prov.is_active,
                    configured=True,
                    status="ok",
                    balance=bal_dec,
                    currency=currency,
                    balance_egp=balance_egp,
                    rate_to_egp=rate_to_egp,
                    error_message=None,
                    updated_at=now,
                )
            )
        except Exception as exc:
            logger.warning(
                "failed_to_fetch_provider_wallet_balance",
                extra={"fields": {"provider": prov.slug, "error": str(exc)}},
            )
            wallets.append(
                AdminProviderWallet(
                    provider_id=prov.id,
                    slug=prov.slug,
                    name=prov.name,
                    is_active=prov.is_active,
                    configured=True,
                    status="error",
                    balance=None,
                    currency=default_currency,
                    balance_egp=None,
                    rate_to_egp=rate_to_egp,
                    error_message=type(exc).__name__,
                    updated_at=now,
                )
            )

    response = AdminProviderWalletsResponse(wallets=wallets, updated_at=now)
    with _wallets_lock:
        _wallets_cache["response"] = response
        _wallets_cache["timestamp"] = now_ts

    return response
