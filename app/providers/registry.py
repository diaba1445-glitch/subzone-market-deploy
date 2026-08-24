"""Provider Registry — maps Provider DB rows to SupplierProvider instances.

This is the single factory for all supplier API adapters. It prevents
hardcoded ``InsightXProvider(settings)`` call sites from proliferating.

Usage:
    from ..providers.registry import get_supplier_provider
    provider_instance = get_supplier_provider(provider_row, settings)

The registry raises ValueError for unknown slugs so that adding a new
provider always requires an explicit code path here.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..config import Settings
from .base import SupplierProvider

if TYPE_CHECKING:
    from ..models import Provider as ProviderRow


def get_supplier_provider(provider: "ProviderRow", settings: Settings) -> SupplierProvider:
    """Return a configured SupplierProvider instance for the given Provider DB row.

    Args:
        provider: A ``Provider`` ORM row from the ``supplier_providers`` table.
        settings: Application settings.

    Returns:
        A ready-to-use SupplierProvider instance.

    Raises:
        ValueError: If ``provider.slug`` is not a known, registered provider.
        RuntimeError: If the provider is not configured in settings.
    """
    slug = provider.slug

    if slug == "insightx":
        if not settings.supplier_is_configured():
            raise RuntimeError(
                "InsightX provider is not configured. "
                "Set INSIGHTX_API_KEY and INSIGHTX_API_BASE_URL."
            )
        from .insightx import InsightXProvider
        return InsightXProvider(settings)

    if slug == "reseller":
        if not settings.reseller_is_configured():
            raise RuntimeError(
                "Reseller API provider is not configured. "
                "Set RESELLER_API_KEY and RESELLER_API_BASE_URL."
            )
        from .reseller import ResellerAPIProvider
        return ResellerAPIProvider(settings)

    raise ValueError(
        f"Unknown provider slug: {slug!r}. "
        "Register it in app/providers/registry.py."
    )
