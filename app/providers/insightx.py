from __future__ import annotations

"""InsightX supplier adapter — Phase 0.6 live-contract implementation.

The following contract was established by a single controlled live order on
2026-08-22 (see docs/INSIGHTX_API_CONTRACT.md for full evidence).

Create-order response envelope (POST /api/v1/orders):
    { "order": { "id": <int>, "product_id", "quantity", "unit_price_usdt",
                 "price", "total_usdt", "status", "codes": ["<string>", ...],
                 "delivered_codes": ["<string>", ...],
                 "idempotency_key", "created_at", "completed_at", "error" } }

Order-status response envelope (GET /api/v1/orders/{order_id}):
    { "order": { "order_id": <int>, "product_id", "product_name", "amount_usdt",
                 "price", "quantity", "status", "codes": ["<string>", ...],
                 "coupons": ["<string>", ...], "created_at", "unit_price_usdt",
                 "completed_at" } }

Key asymmetry: POST uses "id"; GET uses "order_id".
Fulfillment model: synchronous (Model A) — codes are returned immediately
                   in the create-order response when status == "completed".
Status vocabulary: "completed" | (other values inferred but not observed;
                   treated as UNKNOWN → FULFILLMENT_REVIEW).
Delivery type: activation codes / coupons — treated as sensitive.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

import httpx

from ..config import Settings
from .base import ProviderContractError, ProviderError, ProviderNotConfigured, SupplierOrderResult


# ---------------------------------------------------------------------------
# Supplier status vocabulary
# ---------------------------------------------------------------------------

class InsightXOrderStatus(StrEnum):
    """Raw status strings returned by the InsightX API.

    Only "completed" was directly observed in the live test.  All other
    values are documented in the supplier reference or inferred; they are
    mapped conservatively so that unknown values surface for human review
    rather than being silently treated as success.
    """
    COMPLETED = "completed"
    PENDING   = "pending"
    PROCESSING = "processing"
    FAILED    = "failed"
    CANCELLED = "cancelled"


# Mapping: InsightX raw status → internal SupplierOrderStatus string
# The internal values align with the Subzone OrderStatus state machine:
#   COMPLETED   → fulfilled immediately  (FULFILLED path)
#   PENDING     → async, poll again      (FULFILLMENT_PROCESSING path)
#   PROCESSING  → async, poll again      (FULFILLMENT_PROCESSING path)
#   FAILED      → supplier error         (FAILED path)
#   CANCELLED   → supplier cancelled     (FAILED path, human review)
#   UNKNOWN     → must not auto-succeed  (FULFILLMENT_REVIEW path)
_STATUS_MAP: dict[str, str] = {
    InsightXOrderStatus.COMPLETED:   "COMPLETED",
    InsightXOrderStatus.PENDING:     "PENDING",
    InsightXOrderStatus.PROCESSING:  "PROCESSING",
    InsightXOrderStatus.FAILED:      "FAILED",
    InsightXOrderStatus.CANCELLED:   "CANCELLED",
}


def map_supplier_status(raw_status: str) -> str:
    """Map a raw InsightX status string to an internal SupplierOrderStatus.

    Unknown statuses are mapped to "UNKNOWN" so the business layer can
    route them to FULFILLMENT_REVIEW rather than auto-completing.
    """
    return _STATUS_MAP.get(raw_status.lower() if raw_status else "", "UNKNOWN")


# ---------------------------------------------------------------------------
# Delivery DTO — codes are sensitive; never log raw values
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InsightXDelivery:
    """Delivery payload parsed from a completed InsightX order.

    The 'codes' list contains activation codes / coupons.  These are
    treated as sensitive data:
    - The __repr__ redacts the code values.
    - Do not log, print, or include in exception messages.
    - Store encrypted at rest when the application supports it.
    """
    codes: list[str]
    code_count: int

    def __repr__(self) -> str:
        return f"InsightXDelivery(code_count={self.code_count}, codes=<redacted>)"


# ---------------------------------------------------------------------------
# Order DTOs
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InsightXOrder:
    """Normalised view of a supplier order (both POST and GET responses)."""
    supplier_order_id: str          # str(id from POST / order_id from GET)
    product_id: str
    quantity: int
    unit_price_usdt: Decimal
    total_usdt: Decimal
    raw_status: str                 # verbatim from supplier
    internal_status: str            # mapped via map_supplier_status()
    delivery: InsightXDelivery | None  # present only when status == completed
    idempotency_key: str | None
    created_at: str | None
    completed_at: str | None
    error_message: str | None
    raw: dict[str, Any]
    is_test: bool = False

    def __repr__(self) -> str:
        return (
            f"InsightXOrder(supplier_order_id={self.supplier_order_id!r}, "
            f"raw_status={self.raw_status!r}, internal_status={self.internal_status!r}, "
            f"delivery={'<present>' if self.delivery else None}, is_test={self.is_test})"
        )


# ---------------------------------------------------------------------------
# Product / balance DTOs
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InsightXProduct:
    supplier_product_id: str
    name: str
    price_usdt: Decimal
    stock: int | None
    available: bool
    raw: dict[str, Any]


@dataclass(frozen=True)
class InsightXBalance:
    balance_usdt: Decimal
    status: str
    rate_limit_per_min: int | None
    raw: dict[str, Any]


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_order_from_post(data: dict[str, Any]) -> InsightXOrder:
    """Parse the inner order object from a POST /api/v1/orders response.

    POST uses "id" (not "order_id") as the supplier order identifier, with
    "order_id" as fallback.
    Delivery codes are in both "codes" and "delivered_codes"; we use "codes"
    as the canonical field because it is present in both POST and GET.
    """
    supplier_id = data.get("id")
    if supplier_id is None:
        supplier_id = data.get("order_id")
    if supplier_id is None:
        raise ProviderContractError(
            "InsightX create-order response missing 'id' field",
            raw=data,
        )
    raw_status = str(data.get("status") or "").lower()
    codes: list[str] = data.get("codes") or []
    delivery = InsightXDelivery(codes=codes, code_count=len(codes)) if codes else None
    is_test = bool(data.get("test"))
    return InsightXOrder(
        supplier_order_id=str(supplier_id),
        product_id=str(data.get("product_id", "")),
        quantity=int(data.get("quantity", 1)),
        unit_price_usdt=Decimal(str(data.get("unit_price_usdt") or 0)),
        total_usdt=Decimal(str(data.get("total_usdt") or data.get("price") or 0)),
        raw_status=raw_status,
        internal_status=map_supplier_status(raw_status),
        delivery=delivery,
        idempotency_key=data.get("idempotency_key"),
        created_at=data.get("created_at"),
        completed_at=data.get("completed_at"),
        error_message=data.get("error") or None,
        raw=data,
        is_test=is_test,
    )


def _parse_order_from_get(data: dict[str, Any]) -> InsightXOrder:
    """Parse the inner order object from GET /api/v1/orders/{order_id}.

    GET uses "order_id" (not "id") as the supplier order identifier.
    GET does not have "delivered_codes"; codes appear in both "codes" and "coupons".
    """
    supplier_id = data.get("order_id")
    if supplier_id is None:
        # Fallback in case the API normalises the field name in the future.
        supplier_id = data.get("id")
    if supplier_id is None:
        raise ProviderContractError(
            "InsightX order-status response missing 'order_id' field",
            raw=data,
        )
    raw_status = str(data.get("status") or "").lower()
    codes: list[str] = data.get("codes") or data.get("coupons") or []
    delivery = InsightXDelivery(codes=codes, code_count=len(codes)) if codes else None
    is_test = bool(data.get("test"))
    return InsightXOrder(
        supplier_order_id=str(supplier_id),
        product_id=str(data.get("product_id", "")),
        quantity=int(data.get("quantity", 1)),
        unit_price_usdt=Decimal(str(data.get("unit_price_usdt") or 0)),
        total_usdt=Decimal(str(data.get("amount_usdt") or data.get("price") or 0)),
        raw_status=raw_status,
        internal_status=map_supplier_status(raw_status),
        delivery=delivery,
        idempotency_key=None,
        created_at=data.get("created_at"),
        completed_at=data.get("completed_at"),
        error_message=None,
        raw=data,
        is_test=is_test,
    )


def _insightx_order_to_result(order: InsightXOrder) -> SupplierOrderResult:
    """Convert an InsightXOrder DTO into the generic SupplierOrderResult.

    The delivery_result field carries only non-sensitive metadata.
    The raw codes are NOT propagated here; callers that need delivery data
    should access the InsightXOrder directly.
    """
    delivery_meta: dict[str, Any] | None = None
    if order.delivery is not None:
        # Deliberately omit actual code values from the generic result.
        delivery_meta = {
            "code_count": order.delivery.code_count,
            "has_codes": order.delivery.code_count > 0,
        }
    return SupplierOrderResult(
        supplier_order_id=order.supplier_order_id,
        status=order.internal_status,
        delivery_result=delivery_meta,
        raw=order.raw,
    )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class InsightXProvider:
    """InsightX supplier adapter using the Phase 0.6 live-verified contract.

    All supplier HTTP interaction is isolated here.  Business services must
    not import httpx or reference InsightX JSON keys directly.

    Thread safety: the underlying httpx.Client is not thread-safe.  Create
    one provider instance per thread or use httpx.AsyncClient in async code.
    """

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.insightx_timeout_seconds)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _ensure(self, path: str, operation: str) -> None:
        if not self.settings.supplier_is_configured():
            raise ProviderNotConfigured("InsightX API key/base URL are not configured")
        if not path:
            raise ProviderContractError(f"InsightX {operation} path is not configured")

    def _auth_headers(self) -> dict[str, str]:
        key = self.settings.insightx_api_key
        prefix = self.settings.insightx_api_key_prefix.strip()
        value = f"{prefix} {key}".strip() if prefix else key
        return {"Accept": "application/json", self.settings.insightx_api_key_header: value}

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any] | list[Any]:
        self._ensure(path, method.lower())
        headers = {**self._auth_headers(), **(extra_headers or {})}
        try:
            response = self.client.request(
                method,
                f"{self.settings.insightx_api_base_url.rstrip('/')}/{path.lstrip('/')}",
                headers=headers,
                json=json_body,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError("InsightX request timed out", code="TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"InsightX request failed: {exc.__class__.__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderContractError(
                "InsightX returned non-JSON data",
                status_code=response.status_code,
            ) from exc
        if not isinstance(payload, (dict, list)):
            raise ProviderContractError(
                "InsightX returned an unexpected response type",
                status_code=response.status_code,
            )
        if response.status_code >= 400:
            supplier_message = payload.get("error") if isinstance(payload, dict) else None
            raise ProviderError(
                "InsightX rejected request",
                status_code=response.status_code,
                code=(
                    str(payload.get("code"))
                    if isinstance(payload, dict) and payload.get("code") is not None
                    else None
                ),
                supplier_message=str(supplier_message) if supplier_message is not None else None,
                raw=payload,
            )
        return payload

    @staticmethod
    def _unwrap(payload: dict[str, Any] | list[Any], *keys: str) -> Any:
        """Return the first matching key from a dict payload, or the payload itself."""
        if isinstance(payload, dict):
            for key in keys:
                if key in payload:
                    return payload[key]
        return payload

    # ------------------------------------------------------------------
    # Health check — unauthenticated reachability probe
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        """Check supplier API health. Does NOT require authentication.

        NOTE: Health check success only verifies network reachability of the API;
        it never implies wallet balance or purchasing capacity.
        """
        path = getattr(self.settings, "insightx_health_path", "/api/v1/health")
        url = f"{self.settings.insightx_api_base_url.rstrip('/')}/{path.lstrip('/')}"
        try:
            response = self.client.get(url, headers={"Accept": "application/json"})
        except httpx.TimeoutException as exc:
            raise ProviderError("InsightX health check timed out", code="TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"InsightX health check failed: {exc.__class__.__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderContractError(
                "InsightX health returned non-JSON data",
                status_code=response.status_code,
            ) from exc
        if response.status_code >= 400:
            raise ProviderError(
                "InsightX health check returned error",
                status_code=response.status_code,
                raw=payload,
            )
        return payload

    # ------------------------------------------------------------------
    # Read-only catalog
    # ------------------------------------------------------------------

    def get_products(self) -> list[dict[str, Any]]:
        """Return the live catalog as normalised dicts, each containing
        'supplier_product_id', 'supplier_cost', 'currency', and all raw fields."""
        self._ensure(self.settings.insightx_products_path, "products")
        payload = self._request("GET", self.settings.insightx_products_path)
        items = self._unwrap(payload, "products", "data")
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ProviderContractError("InsightX products response must contain a products list")
        normalized: list[dict[str, Any]] = []
        for item in items:
            product_id = item.get("id")
            name = item.get("name")
            cost = item.get("price_usdt")
            if product_id is None or not name or cost is None:
                raise ProviderContractError("InsightX product requires id, name, and price_usdt")
            stock = item.get("stock")
            available = bool(item.get("available"))
            if stock is not None:
                available = available and int(stock) > 0
            normalized.append({
                **item,
                "supplier_product_id": str(product_id),
                "supplier_cost": str(Decimal(str(cost))),
                "currency": "USDT",
                "availability": available,
            })
        return normalized

    def get_product(self, product_id: str) -> dict[str, Any]:
        """Exact lookup within the verified catalog endpoint.

        No separate product-detail endpoint is documented.
        """
        for product in self.get_products():
            if str(product["supplier_product_id"]) == str(product_id):
                return product
        raise ProviderContractError(
            f"InsightX product {product_id} was not found in the catalog"
        )

    def get_balance(self) -> dict[str, Any]:
        self._ensure(self.settings.insightx_balance_path, "balance")
        payload = self._request("GET", self.settings.insightx_balance_path)
        data = self._unwrap(payload, "data")
        if not isinstance(data, dict) or data.get("balance_usdt") is None:
            raise ProviderContractError(
                "InsightX balance response must contain balance_usdt"
            )
        return {**data, "balance": Decimal(str(data["balance_usdt"])), "currency": "USDT"}

    # ------------------------------------------------------------------
    # Order creation — Phase 0.6 live-contract implementation
    # ------------------------------------------------------------------

    def build_create_order_request(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        test_mode: bool | None = None,
    ) -> dict[str, Any]:
        """Return the validated request parameters without executing a network call.

        Used by unit tests to verify request construction.
        """
        if quantity < 1:
            raise ProviderContractError("InsightX quantity must be positive")
        try:
            numeric_product_id = int(product_id)
        except (TypeError, ValueError) as exc:
            raise ProviderContractError("InsightX product_id must be numeric") from exc
        headers: dict[str, str] = {"Idempotency-Key": idempotency_key}
        effective_test_mode = (
            test_mode
            if test_mode is not None
            else getattr(self.settings, "insightx_test_mode", False)
        )
        if effective_test_mode:
            headers["X-Test-Mode"] = "true"
        return {
            "method": "POST",
            "path": self.settings.insightx_create_order_path,
            "headers": headers,
            "json": {"product_id": numeric_product_id, "quantity": quantity},
        }

    def create_order(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        test_mode: bool | None = None,
    ) -> SupplierOrderResult:
        """Place ONE supplier order and return the normalised result.

        Contract (OBSERVED 2026-08-22):
          POST /api/v1/orders
          Body: {"product_id": <int>, "quantity": <int>}
          Header: Idempotency-Key: <unique string>
          Success: HTTP 200, {"order": {<InsightXOrder fields>}}
          Fulfillment model: synchronous — codes are in the response immediately.

        Safety rules enforced here:
          - Validates arguments before sending any network request.
          - A timed-out POST must NOT be automatically retried by this method.
            The caller must check GET /api/v1/orders/{idempotency_key or supplier_id}
            before deciding to retry, to avoid double-charging.
          - The idempotency key is included so that a safe replay returns the
            same order rather than creating a duplicate.
        """
        self._ensure(self.settings.insightx_create_order_path, "create order")
        req = self.build_create_order_request(
            product_id, quantity, idempotency_key, test_mode=test_mode
        )
        payload = self._request(
            "POST",
            req["path"],
            json_body=req["json"],
            extra_headers=req["headers"],
        )
        order_envelope = self._unwrap(payload, "order", "data")
        if not isinstance(order_envelope, dict):
            raise ProviderContractError(
                "InsightX create-order response must contain an 'order' object",
                raw=payload,
            )
        order = _parse_order_from_post(order_envelope)
        return _insightx_order_to_result(order)

    def create_order_typed(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        test_mode: bool | None = None,
    ) -> InsightXOrder:
        """Like create_order() but returns the full InsightXOrder DTO.

        Use this when the business layer needs access to delivery codes.
        The caller is responsible for secure handling of InsightXOrder.delivery.
        """
        self._ensure(self.settings.insightx_create_order_path, "create order")
        req = self.build_create_order_request(
            product_id, quantity, idempotency_key, test_mode=test_mode
        )
        payload = self._request(
            "POST",
            req["path"],
            json_body=req["json"],
            extra_headers=req["headers"],
        )
        order_envelope = self._unwrap(payload, "order", "data")
        if not isinstance(order_envelope, dict):
            raise ProviderContractError(
                "InsightX create-order response must contain an 'order' object",
                raw=payload,
            )
        return _parse_order_from_post(order_envelope)

    # ------------------------------------------------------------------
    # Order status
    # ------------------------------------------------------------------

    def get_order(self, order_id: str) -> SupplierOrderResult:
        """Fetch a single order by the supplier's order ID.

        Contract (OBSERVED 2026-08-22):
          GET /api/v1/orders/{order_id}
          Response envelope: {"order": {<order fields using "order_id" key>}}
        """
        self._ensure(self.settings.insightx_order_path, "order status")
        payload = self._request(
            "GET",
            self.settings.insightx_order_path.format(order_id=order_id),
        )
        order_envelope = self._unwrap(payload, "order", "data")
        if not isinstance(order_envelope, dict):
            raise ProviderContractError(
                "InsightX order-status response must contain an 'order' object"
            )
        order = _parse_order_from_get(order_envelope)
        return _insightx_order_to_result(order)

    def get_order_typed(self, order_id: str) -> InsightXOrder:
        """Like get_order() but returns the full InsightXOrder DTO."""
        self._ensure(self.settings.insightx_order_path, "order status")
        payload = self._request(
            "GET",
            self.settings.insightx_order_path.format(order_id=order_id),
        )
        order_envelope = self._unwrap(payload, "order", "data")
        if not isinstance(order_envelope, dict):
            raise ProviderContractError(
                "InsightX order-status response must contain an 'order' object"
            )
        return _parse_order_from_get(order_envelope)

    def get_orders(self) -> list[dict[str, Any]]:
        self._ensure(self.settings.insightx_orders_path, "orders")
        payload = self._request("GET", self.settings.insightx_orders_path)
        data = self._unwrap(payload, "orders", "data")
        if not isinstance(data, list) or not all(isinstance(i, dict) for i in data):
            raise ProviderContractError(
                "InsightX orders response must contain an orders list"
            )
        return data
