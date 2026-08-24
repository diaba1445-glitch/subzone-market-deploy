"""Tests for the Reseller API provider (catalog-only, Phase 2).

Tests are fully offline: all HTTP calls are mocked. No real API credentials
are used or asserted. The API key is never logged or printed.
"""
from __future__ import annotations

import pytest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from app.providers.reseller import (
    RESELLER_NATIVE_CURRENCY,
    PRODUCT_TYPE_CDK,
    PRODUCT_TYPE_TEAM_INVITE,
    ResellerAPIProvider,
)
from app.providers.base import ProviderContractError, ProviderError
from app.config import Settings


@pytest.fixture
def reseller_settings():
    return Settings(
        database_url="sqlite://",
        reseller_api_base_url="https://test.example.com/api",
        reseller_api_key="rsk_test_key",
        reseller_api_timeout_seconds=10,
        reseller_api_unit_price_egp_rate=0,  # unconfigured by default
    )


@pytest.fixture
def provider(reseller_settings):
    return ResellerAPIProvider(reseller_settings)


def _mock_get_ok(provider, path, response_json):
    """Patch provider._get to return response_json for the given path."""
    original = provider._get

    def patched(p):
        if p == path:
            return response_json
        return original(p)

    return patch.object(provider, "_get", side_effect=patched)


# ---------------------------------------------------------------------------
# get_products() normalisation
# ---------------------------------------------------------------------------


class TestGetProductsNormalisation:
    def test_cdk_product_normalised_correctly(self, provider):
        raw_response = {
            "products": [
                {
                    "id": 42,
                    "name": "Netflix 1 Month",
                    "slug": "netflix-1m",
                    "description": "1 month subscription",
                    "product_type": "cdk",
                    "retail_price": "25.00",
                    "your_unit_price": "18.50",
                    "stock": None,  # unlimited
                    "inputs": [],
                    "delivery_instructions": "Redeem at netflix.com",
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        p = products[0]
        assert p["supplier_product_id"] == "42"
        assert p["id"] == "42"
        assert p["name"] == "Netflix 1 Month"
        assert p["currency"] == RESELLER_NATIVE_CURRENCY
        assert Decimal(p["supplier_cost"]) == Decimal("18.50")
        # stock=None → unlimited → available=True, stock=None
        assert p["availability"] is True
        assert p["stock"] is None
        assert p["hidden_from_store"] is False  # cdk is not hidden
        assert p["reseller_product_type"] == "cdk"
        assert p["reseller_raw_unit_price"] == "18.50"

    def test_team_invite_product_is_flagged_hidden(self, provider):
        raw_response = {
            "products": [
                {
                    "id": 99,
                    "name": "ChatGPT Plus Team",
                    "slug": "chatgpt-team",
                    "product_type": "team_invite",
                    "your_unit_price": "22.00",
                    "stock": None,
                    "inputs": [{"name": "email", "type": "email"}],
                    "delivery_instructions": None,
                    "description": None,
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        p = products[0]
        assert p["hidden_from_store"] is True  # must be blocked from store
        assert p["reseller_product_type"] == PRODUCT_TYPE_TEAM_INVITE
        assert p["reseller_inputs"] == [{"name": "email", "type": "email"}]

    def test_stock_zero_means_unavailable(self, provider):
        raw_response = {
            "products": [
                {
                    "id": 7,
                    "name": "Out of Stock Item",
                    "your_unit_price": "5.00",
                    "stock": 0,
                    "product_type": "cdk",
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert products[0]["availability"] is False
        assert products[0]["stock"] == 0

    def test_stock_nonzero_means_available(self, provider):
        raw_response = {
            "products": [
                {
                    "id": 8,
                    "name": "In Stock Item",
                    "your_unit_price": "10.00",
                    "stock": 5,
                    "product_type": "cdk",
                }
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert products[0]["availability"] is True
        assert products[0]["stock"] == 5

    def test_product_missing_required_fields_is_skipped(self, provider):
        """Products without id, name, or your_unit_price are skipped gracefully."""
        raw_response = {
            "products": [
                {"id": 1, "name": "No Price"},          # missing your_unit_price
                {"name": "No ID", "your_unit_price": "5.00"},  # missing id
                {
                    "id": 3,
                    "name": "Valid",
                    "your_unit_price": "8.00",
                    "product_type": "cdk",
                },
            ]
        }
        with patch.object(provider, "_get", return_value=raw_response):
            products = provider.get_products()

        assert len(products) == 1
        assert products[0]["supplier_product_id"] == "3"

    def test_empty_products_list_returns_empty(self, provider):
        with patch.object(provider, "_get", return_value={"products": []}):
            products = provider.get_products()
        assert products == []

    def test_missing_products_key_raises_contract_error(self, provider):
        with patch.object(provider, "_get", return_value={"data": []}):
            with pytest.raises(ProviderContractError, match="products"):
                provider.get_products()

    def test_non_list_products_raises_contract_error(self, provider):
        with patch.object(provider, "_get", return_value={"products": "not-a-list"}):
            with pytest.raises(ProviderContractError):
                provider.get_products()


# ---------------------------------------------------------------------------
# get_balance()
# ---------------------------------------------------------------------------


class TestGetBalance:
    def test_balance_normalised_from_me_endpoint(self, provider):
        raw_me = {
            "reseller_id": 123,
            "name": "Test Reseller",
            "discount_percent": "10.0",
            "balance": "45.50",
        }
        with patch.object(provider, "_get", return_value=raw_me):
            result = provider.get_balance()

        assert result["balance"] == "45.50"
        assert result["currency"] == RESELLER_NATIVE_CURRENCY
        assert result["reseller_id"] == 123
        # Sensitive: name/discount are non-secret but still returned for admin display
        assert result["name"] == "Test Reseller"

    def test_missing_balance_field_raises_contract_error(self, provider):
        with patch.object(provider, "_get", return_value={"reseller_id": 1}):
            with pytest.raises(ProviderContractError, match="balance"):
                provider.get_balance()

    def test_non_decimal_balance_raises_contract_error(self, provider):
        with patch.object(provider, "_get", return_value={"balance": "not-a-number"}):
            with pytest.raises(ProviderContractError):
                provider.get_balance()


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


class TestErrorHandling:
    def test_401_raises_provider_error_with_safe_message(self, provider):
        """401 must NOT include the API key in the error message."""
        import httpx

        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.is_success = False
        mock_response.json.return_value = {
            "code": "unauthorized",
            "message": "Invalid or missing API key",
            "request_id": "req-abc123",
        }

        with patch.object(provider._client, "get", return_value=mock_response):
            with pytest.raises(ProviderError) as exc_info:
                provider.get_products()

        error_msg = str(exc_info.value)
        # Key must never appear in error messages
        assert "rsk_test_key" not in error_msg
        assert "authentication" in error_msg.lower() or "key" in error_msg.lower() or "unauthorized" in error_msg.lower()

    def test_403_raises_provider_error(self, provider):
        import httpx

        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_response.is_success = False
        mock_response.json.return_value = {
            "code": "forbidden",
            "message": "Access forbidden",
            "request_id": "req-xyz",
        }

        with patch.object(provider._client, "get", return_value=mock_response):
            with pytest.raises(ProviderError, match="forbidden"):
                provider.get_products()

    def test_timeout_raises_provider_error(self, provider):
        import httpx

        with patch.object(
            provider._client,
            "get",
            side_effect=httpx.TimeoutException("timed out"),
        ):
            with pytest.raises(ProviderError, match="timed out"):
                provider.get_products()

    def test_order_placement_calls_post_v1_orders(self, provider):
        """Phase 3: create_order makes POST /v1/orders (HTTP 201).
        Verify the endpoint is reached and InsufficientBalanceError is raised
        on an insufficient_balance response."""
        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "code": "insufficient_balance",
            "message": "Insufficient balance",
            "request_id": "req-test",
        }
        with patch.object(provider._client, "post", return_value=mock_response):
            from app.providers.base import InsufficientBalanceError
            with pytest.raises(InsufficientBalanceError):
                provider.create_order("42", 1, "idem-key-123")

    def test_get_order_calls_get_v1_orders_id(self, provider):
        """Phase 3: get_order makes GET /v1/orders/{id}.
        Verify the endpoint is reached and ProviderContractError is raised
        on a missing order_id response."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.is_success = True
        # Response missing order_id -> ProviderContractError
        mock_response.json.return_value = {"status": "paid"}
        with patch.object(provider._client, "get", return_value=mock_response):
            from app.providers.base import ProviderContractError
            with pytest.raises(ProviderContractError, match="order_id"):
                provider.get_order("456")

    def test_get_orders_raises_network_error_on_connect_failure(self, provider):
        """Phase 3: get_orders wraps network errors as ProviderError."""
        import httpx
        with patch.object(
            provider._client, "get",
            side_effect=httpx.ConnectError("getaddrinfo failed"),
        ):
            from app.providers.base import ProviderError
            with pytest.raises(ProviderError, match="network error"):
                provider.get_orders()


# ---------------------------------------------------------------------------
# API key security: ensure the key never leaks into logs
# ---------------------------------------------------------------------------


class TestApiKeyNeverLeaks:
    def test_auth_header_uses_bearer_prefix(self, provider):
        headers = provider._auth_headers()
        assert "Authorization" in headers
        assert headers["Authorization"].startswith("Bearer ")
        # Key is present in the header (correct) but NOT in any log/repr
        assert "rsk_test_key" in headers["Authorization"]

    def test_provider_repr_does_not_contain_key(self, provider):
        """repr/str must not accidentally expose the API key."""
        assert "rsk_test_key" not in repr(provider)
        assert "rsk_test_key" not in str(provider)
