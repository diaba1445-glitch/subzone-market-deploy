from __future__ import annotations

from decimal import Decimal

from app.config import Settings
from app.models import Category, Product
from app.providers.insightx import InsightXProvider
from app.providers.base import ProviderContractError
from app.pricing import money
from app.security import RateLimiter, verify_hmac_signature
from app.services.catalog import CatalogService


class FakeCatalogSupplier:
    def get_products(self):
        return [{"id": "supplier-1", "name": "Premium App", "cost": "5.00", "category": "Apps", "currency": "EGP", "availability": True}]


class FakeUsdtSupplier:
    def get_products(self):
        return [{"id": "supplier-usdt-1", "name": "USDT App", "price_usdt": "5.00", "currency": "USDT", "available": True, "stock": 2}]


def test_catalog_sync_caches_products_and_calculates_price(db, settings):
    from app.services.catalog_approval_service import CatalogApprovalService
    from app.models import CatalogChange, ResourceProduct

    service = CatalogService(db, FakeCatalogSupplier(), settings)
    res = service.sync()
    assert res.fetched == 1
    rp = db.query(ResourceProduct).one()
    assert rp.supplier_product_id == "supplier-1"
    change = db.query(CatalogChange).one()
    assert change.status == "PENDING"
    CatalogApprovalService(db).approve_change(change.id)
    product = db.query(Product).one()
    assert product.supplier_product_id == "supplier-1"
    # cost=5, fixed markup=10 → subtotal=15, 3% fee=0.45 → customer_price=15.45
    # (conftest settings has payment_gateway_fee_percent=3.0)
    assert money(product.customer_price) == Decimal("15.45")
    assert db.query(Category).one().slug == "apps"


def test_catalog_refuses_cross_currency_without_explicit_rate(db, settings):
    # Must use explicit insightx_usdt_to_customer_rate=0 to test the guard.
    # The global .env may have a non-zero rate; we need to explicitly clear it here.
    from app.config import Settings
    no_rate_settings = Settings(
        database_url="sqlite://",
        default_currency="EGP",
        default_markup_type=settings.default_markup_type,
        default_markup_value=settings.default_markup_value,
        payment_gateway_fee_percent=settings.payment_gateway_fee_percent,
        default_payment_fee_percent=settings.default_payment_fee_percent,
        gateway_fee_fail_closed=settings.gateway_fee_fail_closed,
        gateway_minimum_price_egp=settings.gateway_minimum_price_egp,
        payment_gateway_webhook_verify_status=settings.payment_gateway_webhook_verify_status,
        min_profit=settings.min_profit,
        insightx_usdt_to_customer_rate=0,  # explicitly no rate — should fail
    )
    service = CatalogService(db, FakeUsdtSupplier(), no_rate_settings)
    try:
        service.sync()
    except ProviderContractError as exc:
        assert "INSIGHTX_USDT_TO_CUSTOMER_RATE" in str(exc)
    else:
        raise AssertionError("USDT supplier costs must not be treated as EGP when rate is 0")


def test_insightx_order_request_structure(settings):
    """Phase 0.6: create_order is live. Verify request structure is correct."""
    import httpx

    provider = InsightXProvider(Settings(insightx_api_base_url="https://example.test", insightx_api_key="server-only"))
    request = provider.build_create_order_request("12", 2, "SUBZ-test")
    assert request["path"] == "/api/v1/orders"
    assert request["json"] == {"product_id": 12, "quantity": 2}
    assert request["headers"] == {"Idempotency-Key": "SUBZ-test"}

    # Verify that create_order sends a POST (using a mock transport)
    methods_seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        methods_seen.append(req.method)
        return httpx.Response(200, json={
            "order": {"id": 1, "product_id": 12, "quantity": 2,
                      "unit_price_usdt": 5.0, "total_usdt": 10.0,
                      "status": "completed", "codes": [],
                      "idempotency_key": "SUBZ-test",
                      "created_at": None, "completed_at": None, "error": None}
        })

    p = InsightXProvider(
        Settings(insightx_api_base_url="https://supplier.test", insightx_api_key="key"),
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = p.create_order("12", 2, "SUBZ-test")
    assert methods_seen == ["POST"]
    assert result.supplier_order_id == "1"


def test_webhook_signature_helper_and_rate_limit():
    body = b"{}"
    assert verify_hmac_signature(body, "sha256=8e1e1e5b3e3dcd5b2b0c3f4cba6c2b0f7f0cf3f2059e2bf6f96ac2d2dd8d8b35", "secret") is False
    limiter = RateLimiter(2, 60)
    assert limiter.allow("user") is True
    assert limiter.allow("user") is True
    assert limiter.allow("user") is False
