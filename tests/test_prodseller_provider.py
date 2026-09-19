"""Comprehensive test suite for ProdSeller API Provider (Provider C).

Tests cover:
- Catalog normalization (CDK and email activation products)
- Balance parsing and failure modes
- Order creation (instant key, multiple keys, email activation)
- Order status polling
- HTTP error mapping (400, 401, 402, 404, 409, 429, 500, timeouts, connection errors)
- Security (ensuring API key, delivery codes, and buyer emails are never logged)
- Idempotency key preservation
- Registry resolution (prodseller, proseller alias, unconfigured, unknown)
- Migration 0041 execution, idempotency, conflict detection, and rollback
- Exchange rate resolution (Case A, Case B, Case C fail-closed)
- Capacity isolation and fail-closed outage behavior
"""
from __future__ import annotations

import logging
from decimal import Decimal
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Base, Category, Product, Provider
from app.pricing import money
from app.providers.base import (
    AuthenticationError,
    InsufficientBalanceError,
    InvalidInputError,
    InvalidProductError,
    ProviderContractError,
    ProviderError,
    SupplierOrderResult,
)
from app.providers.prodseller import (
    PRODSELLER_NATIVE_CURRENCY,
    ProdSellerProvider,
    _map_prodseller_status,
)
from app.providers.registry import get_supplier_provider, normalize_provider_slug
from app.services.capacity import CapacitySnapshot, SupplierCapacityService
from app.services.catalog import CatalogService
from app.services.orders import OrderService


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def prodseller_settings():
    return Settings(
        database_url="sqlite://",
        prodseller_api_base_url="https://test.prodseller.com/v1",
        prodseller_api_key="psk_test_secret_key_1234567890abcdef",
        prodseller_api_timeout_seconds=10,
        prodseller_usdt_to_customer_rate=0,
        insightx_api_base_url="https://test.insightx.com",
        insightx_api_key="ix_test_key",
        insightx_usdt_to_customer_rate=0,
        reseller_api_base_url="https://test.reseller.com",
        reseller_api_key="rsk_test_key",
        reseller_api_unit_price_egp_rate=0,
        default_currency="EGP",
        preflight_supplier_balance_check=True,
        preflight_supplier_balance_fail_closed=True,
    )


@pytest.fixture
def provider(prodseller_settings):
    return ProdSellerProvider(prodseller_settings)


# ---------------------------------------------------------------------------
# 1. Catalog Normalization Tests
# ---------------------------------------------------------------------------


class TestProdSellerCatalog:
    def test_instant_cdk_product_normalization(self, provider):
        raw_response = {
            "products": [
                {
                    "id": "64abc123456789",
                    "name": "Netflix 1 Month Ultra",
                    "description": "Premium 4K streaming account",
                    "price": 4.99,
                    "publicPrice": 5.99,
                    "inStock": True,
                    "stock": 25,
                    "delivery": {"type": "instant"},
                    "requiresEmailActivation": False,
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        p = products[0]
        assert p["supplier_product_id"] == "64abc123456789"
        assert p["id"] == "64abc123456789"
        assert p["name"] == "Netflix 1 Month Ultra"
        assert p["description"] == "Premium 4K streaming account"
        assert p["currency"] == PRODSELLER_NATIVE_CURRENCY
        assert Decimal(p["supplier_cost"]) == Decimal("4.99")
        assert p["availability"] is True
        assert p["stock"] == 25
        assert p["requires_email_activation"] is False
        assert p["reseller_product_type"] == "cdk"
        assert p["reseller_inputs"] == []
        assert p["hidden_from_store"] is False

    def test_email_activation_product_normalization(self, provider):
        raw_response = {
            "products": [
                {
                    "id": "64def987654321",
                    "name": "Canva Pro 1 Year",
                    "description": "Invite link sent to customer email",
                    "price": 9.99,
                    "publicPrice": 14.99,
                    "inStock": True,
                    "stock": None,
                    "requiresEmailActivation": True,
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        p = products[0]
        assert p["supplier_product_id"] == "64def987654321"
        assert p["requires_email_activation"] is True
        assert p["reseller_product_type"] == "team_invite"
        assert len(p["reseller_inputs"]) == 1
        field = p["reseller_inputs"][0]
        assert field["name"] == "email"
        assert field["type"] == "email"
        assert field["required"] is True

    def test_malformed_catalog_responses(self, provider):
        # Missing 'products' key
        with patch.object(provider, "_get", return_value={"wrong_key": []}):
            with pytest.raises(ProviderContractError, match="missing 'products'"):
                provider.get_products()

        # 'products' is not a list
        with patch.object(provider, "_get", return_value={"products": "invalid"}):
            with pytest.raises(ProviderContractError, match="not a list"):
                provider.get_products()

        # Item missing id/name/price is skipped safely with a warning
        with patch.object(provider, "_get", return_value={"products": [{"name": "No ID", "price": 5}]}):
            assert provider.get_products() == []


# ---------------------------------------------------------------------------
# 2. Balance Tests
# ---------------------------------------------------------------------------


class TestProdSellerBalance:
    def test_successful_balance_parsing(self, provider):
        raw_response = {
            "telegramId": 987654321,
            "username": "subzone_operator",
            "balance": 150.75,
            "membership": "gold",
        }
        with patch.object(provider, "_get", return_value=raw_response):
            bal = provider.get_balance()

        assert Decimal(bal["balance"]) == Decimal("150.75")
        assert bal["currency"] == "USDT"
        assert bal["telegram_id"] == 987654321
        assert bal["username"] == "subzone_operator"

    def test_zero_balance_parsing(self, provider):
        raw_response = {"balance": 0.00}
        with patch.object(provider, "_get", return_value=raw_response):
            bal = provider.get_balance()
        assert Decimal(bal["balance"]) == Decimal("0.00")

    def test_malformed_balance_response(self, provider):
        with patch.object(provider, "_get", return_value={"status": "ok"}):
            with pytest.raises(ProviderContractError, match="missing 'balance'"):
                provider.get_balance()


# ---------------------------------------------------------------------------
# 3. Order Placement & Status Tests
# ---------------------------------------------------------------------------


class TestProdSellerOrders:
    def test_instant_cdk_single_key_order(self, provider):
        raw_response = {
            "orderId": "ord_ps_1001",
            "status": "delivered",
            "productId": "prod_1",
            "quantity": 1,
            "amount": 4.99,
            "deliveredKey": "NETFLIX-KEY-ABCD-1234",
        }
        with patch.object(provider, "_post", return_value=raw_response) as mock_post:
            result = provider.create_order("prod_1", 1, "subzone-idemp-101")

        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        assert kwargs["extra_headers"] == {"Idempotency-Key": "subzone-idemp-101"}
        assert kwargs["json_body"] == {"productId": "prod_1", "quantity": 1}

        assert result.supplier_order_id == "ord_ps_1001"
        assert result.status == "COMPLETED"
        assert result.delivery_result is not None
        assert result.delivery_result["code_count"] == 1
        assert result.delivery_result["codes"] == ["NETFLIX-KEY-ABCD-1234"]

    def test_instant_cdk_multiple_keys_order(self, provider):
        raw_response = {
            "orderId": "ord_ps_1002",
            "status": "delivered",
            "productId": "prod_2",
            "quantity": 2,
            "amount": 9.98,
            "deliveredKeys": ["KEY-01", "KEY-02"],
        }
        with patch.object(provider, "_post", return_value=raw_response):
            result = provider.create_order("prod_2", 2, "subzone-idemp-102")

        assert result.status == "COMPLETED"
        assert result.delivery_result["code_count"] == 2
        assert result.delivery_result["codes"] == ["KEY-01", "KEY-02"]

    def test_email_activation_order(self, provider):
        raw_response = {
            "orderId": "ord_ps_1003",
            "status": "paid",
            "productId": "canva_prod",
            "quantity": 1,
            "amount": 9.99,
            "activation": {"emails": ["buyer@example.com"], "eta": "ASAP"},
        }
        with patch.object(provider, "_post", return_value=raw_response) as mock_post:
            result = provider.create_order(
                "canva_prod", 1, "subzone-idemp-103", inputs={"email": "buyer@example.com"}
            )

        _, kwargs = mock_post.call_args
        assert kwargs["json_body"] == {
            "productId": "canva_prod",
            "quantity": 1,
            "email": "buyer@example.com",
        }
        assert result.status == "PROCESSING"  # 'paid' maps to PROCESSING, not COMPLETED!

    def test_status_mapping_cases(self):
        assert _map_prodseller_status("delivered") == "COMPLETED"
        assert _map_prodseller_status("completed") == "COMPLETED"
        assert _map_prodseller_status("paid") == "PROCESSING"
        assert _map_prodseller_status("pending") == "PROCESSING"
        assert _map_prodseller_status("processing") == "PROCESSING"
        assert _map_prodseller_status("failed") == "FAILED"
        assert _map_prodseller_status("cancelled") == "CANCELLED"
        assert _map_prodseller_status("unexpected_unknown") == "PROCESSING"


# ---------------------------------------------------------------------------
# 4. HTTP Error Mapping Tests
# ---------------------------------------------------------------------------


class TestProdSellerErrorMapping:
    @pytest.mark.parametrize(
        ("status_code", "expected_exc"),
        [
            (400, InvalidInputError),
            (401, AuthenticationError),
            (402, InsufficientBalanceError),
            (404, InvalidProductError),
            (409, ProviderError),
            (429, ProviderError),
            (500, ProviderError),
        ],
    )
    def test_http_status_code_mapping(self, provider, status_code, expected_exc):
        mock_response = httpx.Response(
            status_code=status_code,
            json={"error": "Something went wrong"},
            request=httpx.Request("GET", "https://test.prodseller.com/v1/balance"),
        )
        with patch.object(provider._client, "get", return_value=mock_response):
            with pytest.raises(expected_exc):
                provider.get_balance()

    def test_timeout_error_handling(self, provider):
        with patch.object(provider._client, "get", side_effect=httpx.TimeoutException("timeout")):
            with pytest.raises(ProviderError) as exc_info:
                provider.get_balance()
            assert exc_info.value.code == "TIMEOUT"

    def test_network_client_error_handling(self, provider):
        with patch.object(
            provider._client, "get", side_effect=httpx.ConnectError("connection refused")
        ):
            with pytest.raises(ProviderError) as exc_info:
                provider.get_balance()
            assert exc_info.value.code == "HTTP_CLIENT_ERROR"


# ---------------------------------------------------------------------------
# 5. Security & Log Sanitization Tests
# ---------------------------------------------------------------------------


class TestProdSellerSecurity:
    def test_sensitive_data_not_in_logs(self, provider, caplog):
        secret_key = provider.settings.prodseller_api_key
        customer_email = "customer_secret@domain.com"
        delivery_code = "SECRET_DELIVERY_KEY_9999"

        raw_response = {
            "orderId": "ord_ps_sec_1",
            "status": "delivered",
            "deliveredKey": delivery_code,
        }

        with caplog.at_level(logging.DEBUG):
            with patch.object(provider, "_post", return_value=raw_response):
                provider.create_order(
                    "p1", 1, "subzone-idemp-sec", inputs={"email": customer_email}
                )

        log_text = caplog.text
        assert secret_key not in log_text, "ProdSeller API Key leaked into logs!"
        assert customer_email not in log_text, "Customer email leaked into logs!"
        assert delivery_code not in log_text, "Delivered activation key leaked into logs!"


# ---------------------------------------------------------------------------
# 6. Provider Registry & Alias Tests
# ---------------------------------------------------------------------------


class TestProdSellerRegistry:
    def test_normalize_provider_slug(self):
        assert normalize_provider_slug("prodseller") == "prodseller"
        assert normalize_provider_slug("proseller") == "prodseller"
        assert normalize_provider_slug("  PROSELLER  ") == "prodseller"
        assert normalize_provider_slug("insightx") == "insightx"
        assert normalize_provider_slug("reseller") == "reseller"

    def test_get_supplier_provider_prodseller(self, prodseller_settings):
        p1 = get_supplier_provider("prodseller", prodseller_settings)
        assert isinstance(p1, ProdSellerProvider)

        # Alias resolution
        p2 = get_supplier_provider("proseller", prodseller_settings)
        assert isinstance(p2, ProdSellerProvider)

    def test_unconfigured_prodseller_raises_runtime_error(self):
        empty_settings = Settings(database_url="sqlite://", prodseller_api_key="")
        with pytest.raises(RuntimeError, match="ProdSeller provider is not configured"):
            get_supplier_provider("prodseller", empty_settings)

    def test_unknown_provider_raises_value_error(self, prodseller_settings):
        with pytest.raises(ValueError, match="Unknown provider slug"):
            get_supplier_provider("unknown_supplier", prodseller_settings)


# ---------------------------------------------------------------------------
# 7. Database Migration 0041 Tests
# ---------------------------------------------------------------------------


class TestMigration0041:
    def test_migration_upgrade_and_downgrade(self):
        import importlib
        m0041 = importlib.import_module("migrations.versions.0041_add_prodseller_provider")

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)

        with engine.begin() as conn:
            now = "2026-09-19T00:00:00Z"
            conn.execute(
                text(
                    "INSERT INTO supplier_providers (id, slug, name, is_active, created_at) "
                    "VALUES (1, 'insightx', 'InsightX Store', 1, :now), "
                    "(2, 'reseller', 'Reseller API', 1, :now)"
                ),
                {"now": now},
            )

        # Mock Alembic op.get_bind
        with patch("alembic.op.get_bind", return_value=engine.connect()):
            # 1. Run upgrade
            m0041.upgrade()

            with engine.connect() as conn:
                row = conn.execute(
                    text("SELECT id, slug, name, is_active FROM supplier_providers WHERE id = 3")
                ).fetchone()
                assert row is not None
                assert row[0] == 3
                assert row[1] == "prodseller"
                assert row[2] == "ProdSeller"
                assert row[3] == 1

            # 2. Test idempotency (run again without error)
            m0041.upgrade()

            # 3. Test downgrade
            m0041.downgrade()
            with engine.connect() as conn:
                row_after_down = conn.execute(
                    text("SELECT id FROM supplier_providers WHERE id = 3")
                ).fetchone()
                assert row_after_down is None

    def test_conflict_detection_occupied_id(self):
        import importlib
        m0041 = importlib.import_module("migrations.versions.0041_add_prodseller_provider")

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)


        with engine.begin() as conn:
            now = "2026-09-19T00:00:00Z"
            conn.execute(
                text(
                    "INSERT INTO supplier_providers (id, slug, name, is_active, created_at) "
                    "VALUES (3, 'conflicting_provider', 'Conflicting', 1, :now)"
                ),
                {"now": now},
            )

        with patch("alembic.op.get_bind", return_value=engine.connect()):
            with pytest.raises(RuntimeError, match="already exists with conflicting slug"):
                m0041.upgrade()


# ---------------------------------------------------------------------------
# 8. Exchange Rate Tests (Case A, Case B, Case C)
# ---------------------------------------------------------------------------


class TestProdSellerExchangeRate:
    def test_case_a_prodseller_rate_takes_precedence(self, db, settings):
        # Case A: PRODSELLER rate = 10, InsightX rate = 12 -> 10
        test_settings = Settings(
            database_url="sqlite://",
            prodseller_api_base_url="https://test.prodseller.com",
            prodseller_api_key="psk_test",
            prodseller_usdt_to_customer_rate=10.0,
            insightx_usdt_to_customer_rate=12.0,
            payment_gateway_fee_percent=3.0,
            gateway_fee_fail_closed=True,
            min_profit=0.0,
        )
        prov = Provider(id=3, slug="prodseller", name="ProdSeller", is_active=True)
        db.add(prov)
        db.commit()

        class MockSupplier:
            def get_products(self):
                return [{
                    "id": "p1",
                    "name": "Test USDT Product",
                    "price": "5.00",
                    "currency": "USDT",
                    "inStock": True,
                }]

        catalog_svc = CatalogService(db, MockSupplier(), test_settings)
        res = catalog_svc.sync(provider_row=prov)
        assert res.fetched == 1
        assert res.saleable == 1

        # Check ResourceProduct pricing: 5 USDT * 10 = 50 EGP
        from app.models import ResourceProduct
        rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "p1"))
        assert rp is not None
        assert Decimal(rp.supplier_cost) == Decimal("50.00")

    def test_case_b_fallback_to_insightx_rate(self, db, settings):
        # Case B: ProdSeller rate = 0, InsightX rate = 12 -> 12
        test_settings = Settings(
            database_url="sqlite://",
            prodseller_api_base_url="https://test.prodseller.com",
            prodseller_api_key="psk_test",
            prodseller_usdt_to_customer_rate=0.0,
            insightx_usdt_to_customer_rate=12.0,
            payment_gateway_fee_percent=3.0,
            gateway_fee_fail_closed=True,
            min_profit=0.0,
        )
        prov = Provider(id=3, slug="prodseller", name="ProdSeller", is_active=True)
        db.add(prov)
        db.commit()

        class MockSupplier:
            def get_products(self):
                return [{
                    "id": "p2",
                    "name": "Fallback Rate Product",
                    "price": "5.00",
                    "currency": "USDT",
                    "inStock": True,
                }]

        catalog_svc = CatalogService(db, MockSupplier(), test_settings)
        res = catalog_svc.sync(provider_row=prov)
        assert res.fetched == 1
        assert res.saleable == 1

        from app.models import ResourceProduct
        rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "p2"))
        assert rp is not None
        assert Decimal(rp.supplier_cost) == Decimal("60.00")  # 5 * 12

    def test_case_c_no_valid_rate_fails_closed(self, db, settings):
        # Case C: ProdSeller rate = 0, InsightX rate = 0 -> fail-closed (available=False, saleable=0)
        test_settings = Settings(
            database_url="sqlite://",
            prodseller_api_base_url="https://test.prodseller.com",
            prodseller_api_key="psk_test",
            prodseller_usdt_to_customer_rate=0.0,
            insightx_usdt_to_customer_rate=0.0,
            payment_gateway_fee_percent=3.0,
            gateway_fee_fail_closed=True,
            min_profit=0.0,
        )
        prov = Provider(id=3, slug="prodseller", name="ProdSeller", is_active=True)
        db.add(prov)
        db.commit()

        class MockSupplier:
            def get_products(self):
                return [{
                    "id": "p3",
                    "name": "No Rate Product",
                    "price": "5.00",
                    "currency": "USDT",
                    "inStock": True,
                }]

        catalog_svc = CatalogService(db, MockSupplier(), test_settings)
        res = catalog_svc.sync(provider_row=prov)
        assert res.fetched == 1
        assert res.saleable == 0
        assert res.unavailable == 1

        from app.models import ResourceProduct
        rp = db.scalar(select(ResourceProduct).where(ResourceProduct.supplier_product_id == "p3"))
        assert rp is not None
        assert rp.availability is False


# ---------------------------------------------------------------------------
# 9. Capacity Isolation & Outage Tests (Section 24)
# ---------------------------------------------------------------------------


class TestProdSellerCapacityIsolation:
    def test_capacity_isolation_across_outages(self, db, prodseller_settings):
        """ProdSeller balance = 100, InsightX balance = 10, Reseller capacity = X.

        Simulate ProdSeller outage -> ProdSeller capacity = 0; InsightX remains 10.
        Simulate InsightX outage -> ProdSeller remains independently usable.
        """
        SupplierCapacityService.reset_cache()

        capacity_svc = SupplierCapacityService(db, prodseller_settings)

        # Baseline: mock both providers returning healthy balances
        mock_ps_provider = MagicMock()
        mock_ps_provider.get_balance.return_value = {"balance": "100.00", "currency": "USDT"}
        mock_ps_provider.get_products.return_value = []

        mock_ix_provider = MagicMock()
        mock_ix_provider.get_balance.return_value = {"balance": "10.00", "currency": "USDT"}
        mock_ix_provider.get_products.return_value = []

        with patch.object(capacity_svc, "_get_provider") as mock_get_prov:
            def side_effect(*args, **kwargs):
                slug = args[0] if args else kwargs.get("provider_slug", "insightx")
                if slug == "prodseller":
                    return mock_ps_provider
                elif slug == "insightx":
                    return mock_ix_provider
                return None

            mock_get_prov.side_effect = side_effect

            snap_ps = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="prodseller")
            snap_ix = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="insightx")

            assert snap_ps.balance_usdt == Decimal("100.00")
            assert snap_ix.balance_usdt == Decimal("10.00")

        # Scenario 1: ProdSeller outage (500 error)
        SupplierCapacityService.reset_cache()
        mock_ps_failing = MagicMock()
        mock_ps_failing.get_balance.side_effect = ProviderError("ProdSeller 500 Outage", status_code=500)

        with patch.object(capacity_svc, "_get_provider") as mock_get_prov:
            def side_effect_outage(*args, **kwargs):
                slug = args[0] if args else kwargs.get("provider_slug", "insightx")
                if slug == "prodseller":
                    return mock_ps_failing
                elif slug == "insightx":
                    return mock_ix_provider
                return None

            mock_get_prov.side_effect = side_effect_outage

            # ProdSeller snapshot must fail closed to 0
            snap_ps_outage = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="prodseller")
            assert snap_ps_outage.balance_usdt == Decimal("0")
            assert snap_ps_outage.is_trusted_for_purchasability is False

            # InsightX MUST remain healthy and isolated at 10.00
            snap_ix_intact = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="insightx")
            assert snap_ix_intact.balance_usdt == Decimal("10.00")
            assert snap_ix_intact.is_trusted_for_purchasability is True

        # Scenario 2: InsightX outage -> ProdSeller remains independently usable
        SupplierCapacityService.reset_cache()
        mock_ix_failing = MagicMock()
        mock_ix_failing.get_balance.side_effect = ProviderError("InsightX 500 Outage", status_code=500)

        with patch.object(capacity_svc, "_get_provider") as mock_get_prov:
            def side_effect_ix_outage(*args, **kwargs):
                slug = args[0] if args else kwargs.get("provider_slug", "insightx")
                if slug == "prodseller":
                    return mock_ps_provider
                elif slug == "insightx":
                    return mock_ix_failing
                return None

            mock_get_prov.side_effect = side_effect_ix_outage

            snap_ix_outage = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="insightx")
            assert snap_ix_outage.balance_usdt == Decimal("0")
            assert snap_ix_outage.is_trusted_for_purchasability is False

            snap_ps_intact = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="prodseller")
            assert snap_ps_intact.balance_usdt == Decimal("100.00")
            assert snap_ps_intact.is_trusted_for_purchasability is True

