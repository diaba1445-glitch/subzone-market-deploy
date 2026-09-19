"""Tests for the InsightX provider — Phase 0.6 live-contract coverage.

All HTTP interactions are mocked using httpx.MockTransport.
No network calls are made.  The mock responses reproduce the exact JSON
captured during the controlled live test on 2026-08-22.
"""
from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from app.config import Settings
from app.providers.base import ProviderContractError, ProviderError
from app.providers.insightx import (
    InsightXDelivery,
    InsightXOrder,
    InsightXProvider,
    map_supplier_status,
)


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

LIVE_CREATE_ORDER_RESPONSE = {
    "order": {
        "id": 59,
        "product_id": 27,
        "quantity": 1,
        "unit_price_usdt": 1.0,
        "price": 1.0,
        "total_usdt": 1.0,
        "status": "completed",
        "codes": ["TPFC26OXIUOA"],
        "delivered_codes": ["TPFC26OXIUOA"],
        "idempotency_key": "TEST-SUBZ-LIVE-a357c80f-1089-45b7-a7c0-127f8080461f",
        "created_at": "2026-08-22T12:59:45.764764+00:00",
        "completed_at": "2026-08-22T12:59:46.871626+00:00",
        "error": None,
    }
}

LIVE_GET_ORDER_RESPONSE = {
    "order": {
        "order_id": 59,
        "product_id": 27,
        "product_name": "Quillbot Premium 1 Months",
        "amount_usdt": 1.0,
        "price": 1.0,
        "quantity": 1,
        "status": "completed",
        "codes": ["TPFC26OXIUOA"],
        "coupons": ["TPFC26OXIUOA"],
        "created_at": "2026-08-22T12:59:45.764764+00:00",
        "unit_price_usdt": 1.0,
        "completed_at": "2026-08-22T12:59:46.871626+00:00",
    }
}

LIVE_PRODUCTS_RESPONSE = {
    "products": [
        {
            "id": 27,
            "name": "Quillbot Premium 1 Months",
            "price_usdt": 1.0,
            "price": 1.0,
            "base_price_usdt": 1.0,
            "stock": 17,
            "available": True,
        }
    ]
}

LIVE_BALANCE_RESPONSE = {
    "balance_usdt": 1.04,
    "key_prefix": "isk_live_REDACT",
    "status": "active",
    "rate_limit_per_min": 60,
    "recent_transactions": [],
}


def make_settings(**overrides) -> Settings:
    base = dict(
        insightx_api_base_url="https://supplier.test",
        insightx_api_key="server-only-test-key",
        insightx_api_key_header="Authorization",
        insightx_api_key_prefix="Bearer",
        insightx_products_path="/api/v1/products",
        insightx_balance_path="/api/v1/balance",
        insightx_create_order_path="/api/v1/orders",
        insightx_order_path="/api/v1/orders/{order_id}",
        insightx_orders_path="/api/v1/orders",
    )
    base.update(overrides)
    return Settings(**base)


# ---------------------------------------------------------------------------
# PART 1 — create_order (POST response contract)
# ---------------------------------------------------------------------------

class TestInsightXCreateOrder:
    def _make_provider(self, handler) -> InsightXProvider:
        return InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )

    def test_create_order_returns_correct_supplier_order_id(self):
        """POST response uses 'id' — must be returned as supplier_order_id."""
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        result = p.create_order("27", 1, "TEST-IKEY-001")
        assert result.supplier_order_id == "59"

    def test_create_order_status_mapped_to_completed(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        result = p.create_order("27", 1, "TEST-IKEY-001")
        assert result.status == "COMPLETED"

    def test_create_order_delivery_metadata_present(self):
        """Generic result must carry code_count metadata but NOT the raw codes."""
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        result = p.create_order("27", 1, "TEST-IKEY-001")
        assert result.delivery_result is not None
        assert result.delivery_result["code_count"] == 1
        assert result.delivery_result["has_codes"] is True
        # Raw codes must NOT be in the generic SupplierOrderResult delivery_result
        assert "TPFC26OXIUOA" not in str(result.delivery_result)

    def test_create_order_typed_returns_delivery_codes(self):
        """create_order_typed() must expose delivery codes for secure handling."""
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        order = p.create_order_typed("27", 1, "TEST-IKEY-001")
        assert isinstance(order, InsightXOrder)
        assert order.delivery is not None
        assert isinstance(order.delivery, InsightXDelivery)
        assert order.delivery.codes == ["TPFC26OXIUOA"]
        assert order.delivery.code_count == 1

    def test_create_order_sends_correct_idempotency_key(self):
        """Idempotency-Key header must be sent verbatim."""
        seen_headers: dict = {}

        def handler(req: httpx.Request) -> httpx.Response:
            seen_headers.update(req.headers)
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        p.create_order("27", 1, "MY-UNIQUE-KEY-XYZ")
        assert seen_headers.get("idempotency-key") == "MY-UNIQUE-KEY-XYZ"

    def test_create_order_sends_numeric_product_id(self):
        """product_id must be sent as integer in JSON body."""
        import json
        seen_body: dict = {}

        def handler(req: httpx.Request) -> httpx.Response:
            seen_body.update(json.loads(req.content))
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = self._make_provider(handler)
        p.create_order("27", 1, "KEY")
        assert seen_body["product_id"] == 27
        assert isinstance(seen_body["product_id"], int)

    def test_create_order_missing_id_field_raises_contract_error(self):
        """If 'id' is absent from POST response, raise ProviderContractError."""
        bad_response = {"order": {"status": "completed", "codes": []}}

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=bad_response)

        p = self._make_provider(handler)
        with pytest.raises(ProviderContractError):
            p.create_order("27", 1, "KEY")

    def test_create_order_no_envelope_raises_contract_error(self):
        """If the response is not wrapped in 'order', raise ProviderContractError."""
        bad_response = [{"id": 1}]

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=bad_response)

        p = self._make_provider(handler)
        with pytest.raises(ProviderContractError):
            p.create_order("27", 1, "KEY")

    def test_create_order_non_numeric_product_id_raises(self):
        p = self._make_provider(lambda r: httpx.Response(200, json={}))
        with pytest.raises(ProviderContractError):
            p.create_order("not-a-number", 1, "KEY")

    def test_create_order_zero_quantity_raises(self):
        p = self._make_provider(lambda r: httpx.Response(200, json={}))
        with pytest.raises(ProviderContractError):
            p.create_order("27", 0, "KEY")


# ---------------------------------------------------------------------------
# PART 2 — Order response parsing
# ---------------------------------------------------------------------------

class TestInsightXOrderResponseParsing:
    def test_post_response_fields_parsed_correctly(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.create_order_typed("27", 1, "KEY")
        assert order.supplier_order_id == "59"
        assert order.product_id == "27"
        assert order.quantity == 1
        assert order.unit_price_usdt == Decimal("1.0")
        assert order.total_usdt == Decimal("1.0")
        assert order.raw_status == "completed"
        assert order.internal_status == "COMPLETED"
        assert order.completed_at == "2026-08-22T12:59:46.871626+00:00"
        assert order.error_message is None

    def test_get_response_fields_parsed_correctly(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_GET_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.get_order_typed("59")
        # GET uses 'order_id' not 'id'
        assert order.supplier_order_id == "59"
        assert order.raw_status == "completed"
        assert order.internal_status == "COMPLETED"
        assert order.delivery is not None
        assert order.delivery.codes == ["TPFC26OXIUOA"]

    def test_get_response_uses_order_id_field(self):
        """GET response 'order_id' must be returned, not 'id'."""
        response = {
            "order": {
                "order_id": 77,   # the canonical GET field
                "id": 999,        # should NOT be used if order_id is present
                "status": "completed",
                "codes": [],
                "quantity": 1,
                "unit_price_usdt": 5.0,
                "amount_usdt": 5.0,
            }
        }

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=response)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        result = p.get_order("77")
        assert result.supplier_order_id == "77"


# ---------------------------------------------------------------------------
# PART 3 — Status mapping
# ---------------------------------------------------------------------------

class TestInsightXStatusMapping:
    def test_completed_maps_to_COMPLETED(self):
        assert map_supplier_status("completed") == "COMPLETED"

    def test_pending_maps_to_PENDING(self):
        assert map_supplier_status("pending") == "PENDING"

    def test_processing_maps_to_PROCESSING(self):
        assert map_supplier_status("processing") == "PROCESSING"

    def test_failed_maps_to_FAILED(self):
        assert map_supplier_status("failed") == "FAILED"

    def test_cancelled_maps_to_CANCELLED(self):
        assert map_supplier_status("cancelled") == "CANCELLED"

    def test_unknown_status_maps_to_UNKNOWN(self):
        assert map_supplier_status("some_future_status") == "UNKNOWN"

    def test_empty_status_maps_to_UNKNOWN(self):
        assert map_supplier_status("") == "UNKNOWN"

    def test_case_insensitive_mapping(self):
        assert map_supplier_status("COMPLETED") == "COMPLETED"
        assert map_supplier_status("Completed") == "COMPLETED"

    def test_unknown_status_in_live_order_result(self):
        """Unknown statuses must NOT auto-succeed; status must be UNKNOWN."""
        response = {
            "order": {
                "id": 100,
                "status": "mystery_status",
                "codes": [],
                "quantity": 1,
                "unit_price_usdt": 1.0,
                "total_usdt": 1.0,
            }
        }

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=response)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        result = p.create_order("27", 1, "KEY")
        assert result.status == "UNKNOWN"
        # Must NOT be treated as completed
        assert result.status != "COMPLETED"


# ---------------------------------------------------------------------------
# PART 4 — Delivery parsing
# ---------------------------------------------------------------------------

class TestInsightXDeliveryParsing:
    def test_delivery_present_when_codes_in_response(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.create_order_typed("27", 1, "KEY")
        assert order.delivery is not None
        assert order.delivery.code_count == 1

    def test_delivery_absent_when_codes_empty(self):
        response = {
            "order": {
                "id": 88,
                "status": "pending",
                "codes": [],
                "quantity": 1,
                "unit_price_usdt": 1.0,
                "total_usdt": 1.0,
            }
        }

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=response)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.create_order_typed("27", 1, "KEY")
        assert order.delivery is None

    def test_delivery_repr_redacts_codes(self):
        d = InsightXDelivery(codes=["SUPERSECRETCODE"], code_count=1)
        assert "SUPERSECRETCODE" not in repr(d)
        assert "redacted" in repr(d)

    def test_order_repr_redacts_delivery(self):
        """InsightXOrder repr must not expose delivery code values."""
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.create_order_typed("27", 1, "KEY")
        r = repr(order)
        assert "TPFC26OXIUOA" not in r

    def test_generic_result_does_not_expose_raw_codes(self):
        """SupplierOrderResult.delivery_result must not contain raw code values."""
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        result = p.create_order("27", 1, "KEY")
        assert result.delivery_result is not None
        # Should contain metadata only
        assert "codes" not in result.delivery_result
        delivery_str = str(result.delivery_result)
        assert "TPFC26OXIUOA" not in delivery_str


# ---------------------------------------------------------------------------
# PART 5 — Supplier error handling
# ---------------------------------------------------------------------------

class TestInsightXSupplierErrors:
    def _make_provider(self, handler) -> InsightXProvider:
        return InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )

    def test_401_invalid_api_key_raises_provider_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": "invalid or missing API key"})

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.get_products()
        assert raised.value.status_code == 401
        assert raised.value.supplier_message == "invalid or missing API key"

    def test_400_validation_error_raised_as_provider_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "product_id (int) required"})

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.create_order("27", 1, "KEY")
        assert raised.value.status_code == 400

    def test_insufficient_balance_4xx_raised_as_provider_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(402, json={"error": "insufficient balance"})

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.create_order("27", 1, "KEY")
        assert raised.value.status_code == 402
        assert raised.value.supplier_message == "insufficient balance"

    def test_500_server_error_raised_as_provider_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": "internal server error"})

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.create_order("27", 1, "KEY")
        assert raised.value.status_code == 500

    def test_timeout_normalized_to_provider_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=req)

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.create_order("27", 1, "KEY")
        assert raised.value.code == "TIMEOUT"

    def test_non_json_response_raises_contract_error(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"<html>error</html>")

        p = self._make_provider(handler)
        with pytest.raises(ProviderContractError):
            p.create_order("27", 1, "KEY")

    def test_raw_payload_preserved_in_provider_error(self):
        raw = {"error": "something went wrong", "code": "ERR_001"}

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(422, json=raw)

        p = self._make_provider(handler)
        with pytest.raises(ProviderError) as raised:
            p.create_order("27", 1, "KEY")
        assert raised.value.raw == raw
        assert raised.value.code == "ERR_001"


# ---------------------------------------------------------------------------
# PART 6 — Unknown status safety
# ---------------------------------------------------------------------------

class TestInsightXUnknownStatus:
    def test_unknown_status_not_classified_as_successful(self):
        response = {
            "order": {
                "id": 200,
                "status": "awaiting_review",
                "codes": ["SOMECODE"],
                "quantity": 1,
                "unit_price_usdt": 1.0,
                "total_usdt": 1.0,
            }
        }

        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=response)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        result = p.create_order("27", 1, "KEY")
        assert result.status == "UNKNOWN"
        # An unknown status that arrives with codes must still not auto-complete.
        assert result.status != "COMPLETED"

    def test_all_known_statuses_map_to_non_unknown(self):
        for raw in ("completed", "pending", "processing", "failed", "cancelled"):
            assert map_supplier_status(raw) != "UNKNOWN", (
                f"Known status {raw!r} incorrectly mapped to UNKNOWN"
            )


# ---------------------------------------------------------------------------
# PART 7 — Duplicate fulfillment protection (idempotency)
# ---------------------------------------------------------------------------

class TestDuplicateFulfillmentProtection:
    def test_idempotency_key_sent_on_every_create_order(self):
        """The Idempotency-Key header must always be present on POST."""
        seen: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req.headers.get("idempotency-key", ""))
            return httpx.Response(200, json=LIVE_CREATE_ORDER_RESPONSE)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        p.create_order("27", 1, "UNIQUE-IKEY-ABC")
        assert len(seen) == 1
        assert seen[0] == "UNIQUE-IKEY-ABC"

    def test_build_create_order_request_contains_idempotency_header(self):
        p = InsightXProvider(make_settings())
        req = p.build_create_order_request("27", 1, "MY-IKEY")
        assert req["headers"]["Idempotency-Key"] == "MY-IKEY"

    def test_read_only_operations_do_not_POST(self):
        """get_products, get_balance, get_orders, get_order must use GET."""
        methods_seen: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            methods_seen.append(req.method)
            if req.url.path == "/api/v1/products":
                return httpx.Response(200, json=LIVE_PRODUCTS_RESPONSE)
            if req.url.path == "/api/v1/balance":
                return httpx.Response(200, json=LIVE_BALANCE_RESPONSE)
            if req.url.path == "/api/v1/orders" and req.method == "GET":
                return httpx.Response(200, json={"orders": []})
            if req.url.path.startswith("/api/v1/orders/"):
                return httpx.Response(200, json=LIVE_GET_ORDER_RESPONSE)
            return httpx.Response(404, json={"error": "not found"})

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        p.get_products()
        p.get_balance()
        p.get_orders()
        p.get_order("59")
        assert all(m == "GET" for m in methods_seen), (
            f"Expected only GET calls; got {methods_seen}"
        )


# ---------------------------------------------------------------------------
# PART 8 — Read-only contract regressions (carry-forward from Phase 0.5)
# ---------------------------------------------------------------------------

class TestReadOnlyContractRegressions:
    def _make_provider(self, handler) -> InsightXProvider:
        return InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )

    def test_products_normalised_correctly(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_PRODUCTS_RESPONSE)

        p = self._make_provider(handler)
        products = p.get_products()
        assert products[0]["supplier_product_id"] == "27"
        assert Decimal(products[0]["supplier_cost"]) == Decimal("1.0")
        assert products[0]["currency"] == "USDT"
        assert products[0]["availability"] is True

    def test_balance_normalised_correctly(self):
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=LIVE_BALANCE_RESPONSE)

        p = self._make_provider(handler)
        bal = p.get_balance()
        assert bal["balance"] == Decimal("1.04")
        assert bal["currency"] == "USDT"

    def test_auth_header_is_bearer_by_default(self):
        seen: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req.headers.get("authorization", ""))
            return httpx.Response(200, json=LIVE_PRODUCTS_RESPONSE)

        p = self._make_provider(handler)
        p.get_products()
        assert seen[0] == "Bearer server-only-test-key"

    def test_x_api_key_auth_form_supported(self):
        def handler(req: httpx.Request) -> httpx.Response:
            assert req.headers["X-API-Key"] == "server-only-test-key"
            return httpx.Response(200, json={"orders": []})

        settings = make_settings()
        settings.insightx_api_key_header = "X-API-Key"
        settings.insightx_api_key_prefix = ""
        p = InsightXProvider(settings, httpx.Client(transport=httpx.MockTransport(handler)))
        assert p.get_orders() == []

    def test_unconfigured_raises_provider_not_configured(self):
        from app.providers.base import ProviderNotConfigured
        s = make_settings(insightx_api_key="")
        p = InsightXProvider(s)
        with pytest.raises(ProviderNotConfigured):
            p.get_products()


# ---------------------------------------------------------------------------
# PART 9 — Base URL, Health, Test Mode, and Order ID Precedence
# ---------------------------------------------------------------------------

class TestBaseUrlHealthAndTestMode:
    def test_default_base_url_and_test_mode_defaults(self):
        s = Settings()
        assert s.insightx_api_base_url == "https://api.insightxpro.store"
        assert s.insightx_test_mode is False
        assert s.insightx_health_path == "/api/v1/health"

    def test_health_endpoint_requires_no_auth(self):
        recorded_headers: dict[str, str] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/api/v1/health"
            assert req.method == "GET"
            recorded_headers.update(dict(req.headers))
            return httpx.Response(200, json={"ok": True, "service": "insight-store-api", "version": "1.0.0"})

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        res = p.health()
        assert res == {"ok": True, "service": "insight-store-api", "version": "1.0.0"}
        assert "authorization" not in recorded_headers
        assert "x-api-key" not in recorded_headers
        assert "x-test-mode" not in recorded_headers

    def test_order_id_parsing_precedence(self):
        from app.providers.insightx import _parse_order_from_post

        # 1. 'id' takes precedence over 'order_id' when both present
        o1 = _parse_order_from_post({
            "id": 101,
            "order_id": 999,
            "product_id": 14,
            "status": "completed",
        })
        assert o1.supplier_order_id == "101"
        assert o1.is_test is False

        # 2. 'order_id' fallback when 'id' is absent
        o2 = _parse_order_from_post({
            "order_id": 202,
            "product_id": 14,
            "status": "completed",
        })
        assert o2.supplier_order_id == "202"
        assert o2.is_test is False

        # 3. Numeric id=0 (test order) produces supplier_order_id="0"
        o3 = _parse_order_from_post({
            "id": 0,
            "order_id": 0,
            "product_id": 14,
            "status": "completed",
            "test": True,
            "codes": ["TEST-ABCD-1234"],
        })
        assert o3.supplier_order_id == "0"
        assert o3.is_test is True
        assert o3.delivery is not None
        assert o3.delivery.codes == ["TEST-ABCD-1234"]

        # 4. Numeric order_id=0 with id absent produces supplier_order_id="0"
        o4 = _parse_order_from_post({
            "order_id": 0,
            "product_id": 14,
            "status": "completed",
            "test": True,
        })
        assert o4.supplier_order_id == "0"
        assert o4.is_test is True

    def test_test_mode_isolation_and_request_headers(self):
        settings = make_settings(insightx_test_mode=False)
        p = InsightXProvider(settings)

        # Default: no X-Test-Mode header
        req_default = p.build_create_order_request("14", 1, "idemp-1")
        assert "X-Test-Mode" not in req_default["headers"]

        # Explicit test_mode=True
        req_test = p.build_create_order_request("14", 1, "idemp-2", test_mode=True)
        assert req_test["headers"]["X-Test-Mode"] == "true"

        # Settings with insightx_test_mode=True
        settings_test = make_settings(insightx_test_mode=True)
        p_test = InsightXProvider(settings_test)
        req_settings_test = p_test.build_create_order_request("14", 1, "idemp-3")
        assert req_settings_test["headers"]["X-Test-Mode"] == "true"

        # Explicit override test_mode=False when setting is True
        req_override = p_test.build_create_order_request("14", 1, "idemp-4", test_mode=False)
        assert "X-Test-Mode" not in req_override["headers"]

    def test_non_order_endpoints_never_send_test_mode_header(self):
        settings = make_settings(insightx_test_mode=True)
        seen_headers: list[dict[str, str]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_headers.append(dict(req.headers))
            if req.url.path == "/api/v1/products":
                return httpx.Response(200, json=LIVE_PRODUCTS_RESPONSE)
            if req.url.path == "/api/v1/balance":
                return httpx.Response(200, json=LIVE_BALANCE_RESPONSE)
            if req.url.path == "/api/v1/orders/59":
                return httpx.Response(200, json=LIVE_GET_ORDER_RESPONSE)
            if req.url.path == "/api/v1/health":
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(200, json={})

        p = InsightXProvider(settings, httpx.Client(transport=httpx.MockTransport(handler)))
        p.get_products()
        p.get_balance()
        p.get_order("59")
        p.health()

        for h in seen_headers:
            assert "x-test-mode" not in h

    def test_create_order_typed_in_test_mode(self):
        test_order_response = {
            "order": {
                "order_id": 0,
                "id": 0,
                "product_id": 14,
                "quantity": 2,
                "price": 1.0,
                "amount_usdt": 2.0,
                "total_usdt": 2.0,
                "status": "completed",
                "codes": ["TEST-A014-0001", "TEST-B014-0002"],
                "test": True,
            }
        }
        seen_test_mode_header: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            assert req.method == "POST"
            assert req.url.path == "/api/v1/orders"
            seen_test_mode_header.append(req.headers.get("X-Test-Mode", ""))
            return httpx.Response(200, json=test_order_response)

        p = InsightXProvider(
            make_settings(),
            httpx.Client(transport=httpx.MockTransport(handler)),
        )
        order = p.create_order_typed("14", 2, "idemp-test", test_mode=True)
        assert seen_test_mode_header == ["true"]
        assert order.supplier_order_id == "0"
        assert order.is_test is True
        assert order.delivery is not None
        assert order.delivery.code_count == 2
        assert order.delivery.codes == ["TEST-A014-0001", "TEST-B014-0002"]

    def test_legacy_railway_url_auto_migrated(self):
        s = Settings(insightx_api_base_url="https://insightxstore-bot-production.up.railway.app")
        assert s.insightx_api_base_url == "https://api.insightxpro.store"

