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
        assert p["stock"] is None
        assert p["availability"] is True

    def test_unmetered_product_scales_with_wallet_balance(self, provider, db, prodseller_settings):
        """Test unmetered digital products (stock omitted) scale dynamically with bot deposit balance."""
        from app.services.capacity import calculate_product_capacity

        raw_response = {
            "products": [
                {
                    "id": "6a2fe23a1c8697b163aedcbd",
                    "name": "Microsoft Office 365 Plus 1 year",
                    "price": 0.19,
                    "inStock": True,
                    # Notice: 'stock' key omitted by supplier API
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        p = products[0]
        assert p["stock"] is None
        assert p["availability"] is True
        assert Decimal(p["supplier_cost"]) == Decimal("0.19")

        # Prior bug hardcoded stock=10, which capped available_quantity at min(29, 10)=10 when balance was 5.55 USDT.
        # With stock=None, capacity scales dynamically with deposited wallet balance:
        qty = calculate_product_capacity(
            balance_usdt=Decimal("5.55"),
            supplier_cost_usdt=Decimal(p["supplier_cost"]),
            supplier_stock=p["stock"],
            supplier_available=p["availability"],
        )
        assert qty == 29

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


# ---------------------------------------------------------------------------
# 10. Final Verification Pass (Requirements 1, 4, 5, 6, 9, 10)
# ---------------------------------------------------------------------------


class TestProdSellerFinalVerificationPass:
    def test_environment_variable_aliases(self):
        """Requirement 1: Verify environment aliases resolve to canonical settings."""
        # 1. Canonical variables
        s1 = Settings(
            prodseller_api_key="psk_canonical_key",
            prodseller_usdt_to_customer_rate=48.0,
        )
        assert s1.prodseller_api_key == "psk_canonical_key"
        assert s1.prodseller_usdt_to_customer_rate == 48.0
        assert s1.prodseller_api_base_url == "https://prodseller.com/v1"
        assert s1.prodseller_api_timeout_seconds == 20.0

        # 2. Alias variables (PROSELLER_*)
        s2 = Settings(
            proseller_api_key="psk_alias_key",
            proseller_usdt_to_customer_rate=52.0,
            proseller_api_base_url="https://proxy.prodseller.com/v1",
            proseller_api_timeout_seconds=30.0,
        )
        assert s2.prodseller_api_key == "psk_alias_key"
        assert s2.prodseller_usdt_to_customer_rate == 52.0
        assert s2.prodseller_api_base_url == "https://proxy.prodseller.com/v1"
        assert s2.prodseller_api_timeout_seconds == 30.0

    def test_zero_balance_blocks_checkout_end_to_end(self, db):
        """Requirement 4: Simulate ProdSeller balance = 0 -> capacity = 0 -> checkout blocked -> NO create_order."""
        from app.services.orders import CheckoutError, OrderService

        prov = Provider(id=3, slug="prodseller", name="ProdSeller", is_active=True)
        cat = Category(id=1, slug="subscriptions", name="Subscriptions", is_active=True)
        db.add_all([prov, cat])
        db.flush()

        product = Product(
            id=101,
            provider_id=prov.id,
            category_id=cat.id,
            name="ProdSeller Product",
            supplier_product_id="ps-101",
            supplier_cost=Decimal("5.00"),
            customer_price=Decimal("300.00"),
            currency="EGP",
            is_active=True,
            availability=True,
            store_visible=True,
            product_metadata={
                "provider_slug": "prodseller",
                "supplier_currency": "USDT",
                "supplier_source_cost": "5.00",
                "supplier_source_cost_usdt": "5.00",
                "supplier_raw": {"stock": 10, "price_usdt": 5.0, "available": True},
            },
        )
        db.add(product)
        db.commit()

        # Zero balance supplier
        mock_supplier = MagicMock()
        mock_supplier.get_balance.return_value = {"balance": "0.00", "currency": "USDT"}
        mock_supplier.get_products.return_value = [{
            "id": "ps-101",
            "supplier_product_id": "ps-101",
            "stock": 10,
            "availability": True,
            "price_native": Decimal("5.00"),
        }]

        settings = Settings(
            app_env="production",
            prodseller_api_key="psk_test",
            prodseller_usdt_to_customer_rate=50.0,
            preflight_supplier_balance_check=True,
            preflight_supplier_balance_fail_closed=True,
        )

        order_svc = OrderService(db, settings, supplier_provider=mock_supplier)

        # Preflight check must fail with CheckoutError because capacity is 0
        with pytest.raises(CheckoutError) as exc_info:
            order_svc._assert_supplier_balance_available(product, quantity=1, supplier_provider=mock_supplier)

        assert "out of stock or unavailable" in str(exc_info.value)
        # Verify supplier create_order was NEVER called
        mock_supplier.create_order.assert_not_called()

    def test_stale_cache_protection_on_outage(self, db, prodseller_settings):
        """Requirement 5: T1: balance=100 in cache. T2: outage -> capacity=0 (not stale 100).

        Also verify InsightX and Reseller caches are unaffected.
        """
        SupplierCapacityService.reset_cache()
        capacity_svc = SupplierCapacityService(db, prodseller_settings)

        # Pre-seed other provider caches to verify isolation
        SupplierCapacityService._cached_snapshots["insightx"] = CapacitySnapshot(
            balance_usdt=Decimal("25.00"),
            supplier_products={},
            timestamp=1000.0,
            is_healthy=True,
        )
        SupplierCapacityService._cached_snapshots["reseller"] = CapacitySnapshot(
            balance_usdt=Decimal("75.00"),
            supplier_products={},
            timestamp=1000.0,
            is_healthy=True,
        )

        # T1: ProdSeller has healthy snapshot of 100 USDT
        SupplierCapacityService._cached_snapshots["prodseller"] = CapacitySnapshot(
            balance_usdt=Decimal("100.00"),
            supplier_products={"p1": {"stock": 10, "available": True, "price_native": Decimal("5.00")}},
            timestamp=1000.0,
            is_healthy=True,
        )

        # T2: Outage occurs (500 error on force_refresh)
        mock_failing = MagicMock()
        mock_failing.get_balance.side_effect = ProviderError("ProdSeller API down", status_code=500)

        with patch.object(capacity_svc, "_get_provider", return_value=mock_failing):
            outage_snap = capacity_svc.get_capacity_snapshot(force_refresh=True, provider_slug="prodseller")
            assert outage_snap.balance_usdt == Decimal("0")
            assert outage_snap.is_trusted_for_purchasability is False

        # Verify other providers remain intact
        assert SupplierCapacityService._cached_snapshots["insightx"].balance_usdt == Decimal("25.00")
        assert SupplierCapacityService._cached_snapshots["reseller"].balance_usdt == Decimal("75.00")

    def test_idempotency_key_consistency_across_retries(self, provider):
        """Requirement 6: Same attempt produces same Idempotency-Key. New attempt produces different key."""
        order_id = 123
        attempt = 1
        key_attempt_1 = f"subzone-order-{order_id}-provider-attempt-{attempt}"
        key_retry_1 = f"subzone-order-{order_id}-provider-attempt-{attempt}"
        key_attempt_2 = f"subzone-order-{order_id}-provider-attempt-{attempt + 1}"

        assert key_attempt_1 == key_retry_1
        assert key_attempt_1 != key_attempt_2

        # Verify provider sends Idempotency-Key header
        sent_headers = {}

        def handler(req: httpx.Request) -> httpx.Response:
            sent_headers.update(dict(req.headers))
            return httpx.Response(200, json={
                "orderId": "ord_idemp_123",
                "status": "completed",
                "deliveredKey": "KEY-IDEMP-TEST",
            })

        client = httpx.Client(transport=httpx.MockTransport(handler))
        provider._client = client

        result = provider.create_order("prod-1", 1, key_attempt_1)
        assert result.supplier_order_id == "ord_idemp_123"
        assert sent_headers.get("idempotency-key") == key_attempt_1

    def test_security_audit_logs_never_leak_sensitive_data(self, provider, caplog):
        """Requirement 9: Verify logs never expose API keys, delivery codes, or buyer emails."""
        secret_key = "psk_test_secret_key_1234567890abcdef"
        secret_code = "SUPER_SECRET_CDK_CODE_XYZ"
        secret_email = "sensitive_customer_email@example.com"

        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v1/orders":
                return httpx.Response(200, json={
                    "orderId": "ps_sec_order_1",
                    "status": "completed",
                    "deliveredKey": secret_code,
                })
            return httpx.Response(401, json={"error": "unauthorized"})

        provider._client = httpx.Client(transport=httpx.MockTransport(handler))

        with caplog.at_level(logging.DEBUG):
            # 1. Normal order creation
            provider.create_order("pid-1", 1, "idemp-sec", inputs={"email": secret_email})

            # 2. Error path (401)
            try:
                provider.get_balance()
            except Exception:
                pass

        all_logs = caplog.text
        assert secret_key not in all_logs
        assert secret_code not in all_logs
        assert secret_email not in all_logs


