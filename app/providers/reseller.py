"""Reseller API Provider -- Phase 3 implementation.

API: https://cgpt-active.pro/telegram/api (verified from OpenAPI spec)

Auth: Authorization: Bearer rsk_<token>
Order create: POST /v1/orders -> HTTP 201 (NOT 200)
Order fetch:  GET /v1/orders/{id} -> HTTP 200
Same OrderResponse schema for both.

Status mapping (data-driven, not inferred):
  status=delivered                  -> COMPLETED
  status=paid + cdk + codes present -> COMPLETED (synchronous delivery)
  status=paid + cdk + no codes      -> PROCESSING
  fulfillment_status=delivered      -> COMPLETED
  fulfillment_status=processing     -> PROCESSING
  fulfillment_status=input_rejected -> REVIEW (-> FULFILLMENT_REVIEW)
  fulfillment_status=failed         -> FAILED
  status=cancelled                  -> CANCELLED
  status=expired                    -> FAILED
  anything else                     -> PROCESSING (safe default)

Error mapping:
  insufficient_balance    -> InsufficientBalanceError (terminal)
  missing_input           -> InvalidInputError
  invalid_email           -> InvalidInputError
  invalid_username        -> InvalidInputError
  product_not_found       -> InvalidProductError
  unauthorized            -> AuthenticationError
  missing_idempotency_key -> ProviderContractError
  others                  -> ProviderError

team_invite (Phase 4):
  Inputs collected from buyer during checkout and passed to create_order().
  If supplier returns input_rejected (fulfillment_status), the order enters
  FULFILLMENT_REVIEW. Admin or the buyer corrects via resubmit_order_input()
  which calls POST /v1/orders/{id}/inputs. A new supplier order is NEVER
  created during correction.

Security: RESELLER_API_KEY NEVER logged or in error messages.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from ..config import Settings
from .base import (
    AuthenticationError,
    InsufficientBalanceError,
    InputCorrectionCapable,  # noqa: F401 — re-exported for isinstance checks
    InvalidInputError,
    InvalidProductError,
    ProviderContractError,
    ProviderError,
    SupplierOrderResult,
    SupplierProvider,
)

logger = logging.getLogger(__name__)

PRODUCT_TYPE_CDK = "cdk"
PRODUCT_TYPE_TEAM_INVITE = "team_invite"
RESELLER_NATIVE_CURRENCY = "RESELLER_NATIVE"

# Maps Reseller API error codes to typed exception classes
_ERROR_CODE_MAP: dict[str, type[ProviderError]] = {
    "insufficient_balance": InsufficientBalanceError,
    "missing_input": InvalidInputError,
    "invalid_email": InvalidInputError,
    "invalid_username": InvalidInputError,
    "product_not_found": InvalidProductError,
    "unauthorized": AuthenticationError,
    "missing_idempotency_key": ProviderContractError,
}


def _map_reseller_status(
    status: str,
    fulfillment_status: str | None,
    product_type: str,
    delivered_codes: list[str],
) -> str:
    """Map Reseller API status fields to an internal supplier order status.

    Returns one of: COMPLETED, PROCESSING, FAILED, CANCELLED, REVIEW.
    REVIEW maps to FULFILLMENT_REVIEW in the fulfillment layer.
    """
    s = (status or "").lower()
    fs = (fulfillment_status or "").lower()
    ptype = (product_type or PRODUCT_TYPE_CDK).lower()

    # Top-level delivered applies to both product types
    if s == "delivered":
        return "COMPLETED"

    if ptype == PRODUCT_TYPE_CDK:
        if s == "paid":
            return "COMPLETED" if delivered_codes else "PROCESSING"
        if s == "cancelled":
            return "CANCELLED"
        if s == "expired":
            return "FAILED"
        return "PROCESSING"

    # team_invite: fulfillment_status is the authoritative field
    if fs == "delivered":
        return "COMPLETED"
    if fs == "input_rejected":
        return "REVIEW"
    if fs == "failed":
        return "FAILED"
    if s == "cancelled":
        return "CANCELLED"
    if s == "expired":
        return "FAILED"
    # processing, awaiting_input, or unknown -> safe default
    return "PROCESSING"


@dataclass(frozen=True)
class ResellerDelivery:
    """Delivery payload. codes are sensitive -- only code_count may be logged."""
    codes: list[str]
    code_count: int
    delivery_instructions: str | None

    def __repr__(self) -> str:
        return (
            f"ResellerDelivery(code_count={self.code_count}, "
            f"codes=<redacted>, "
            f"has_instructions={self.delivery_instructions is not None})"
        )


@dataclass(frozen=True)
class ResellerOrder:
    """Normalised Reseller API order (same schema for POST 201 and GET 200)."""
    supplier_order_id: str
    product_id: str
    product_type: str
    quantity: int
    unit_price: Decimal
    amount: Decimal
    raw_status: str
    raw_fulfillment_status: str | None
    internal_status: str
    delivery: ResellerDelivery | None
    idempotency_key: str | None
    created_at: str | None
    delivered_at: str | None
    raw: dict[str, Any]

    def __repr__(self) -> str:
        return (
            f"ResellerOrder(supplier_order_id={self.supplier_order_id!r}, "
            f"product_type={self.product_type!r}, "
            f"raw_status={self.raw_status!r}, "
            f"fulfillment_status={self.raw_fulfillment_status!r}, "
            f"internal_status={self.internal_status!r}, "
            f"delivery={'<present>' if self.delivery else None})"
        )


def _parse_order_response(data: dict[str, Any]) -> ResellerOrder:
    """Parse a Reseller API OrderResponse dict into a ResellerOrder DTO."""
    order_id = data.get("order_id")
    if order_id is None:
        raise ProviderContractError(
            "Reseller API order response missing 'order_id' field",
            raw=data,
        )
    raw_status = str(data.get("status") or "").lower()
    fulfillment_status = data.get("fulfillment_status")
    product_type = str(data.get("product_type") or PRODUCT_TYPE_CDK).lower()
    delivered_codes: list[str] = data.get("delivered_codes") or []
    delivery_instructions: str | None = data.get("delivery_instructions")

    delivery: ResellerDelivery | None = None
    if delivered_codes:
        delivery = ResellerDelivery(
            codes=delivered_codes,
            code_count=len(delivered_codes),
            delivery_instructions=delivery_instructions,
        )

    internal_status = _map_reseller_status(
        raw_status, fulfillment_status, product_type, delivered_codes
    )

    return ResellerOrder(
        supplier_order_id=str(order_id),
        product_id=str(data.get("product_id", "")),
        product_type=product_type,
        quantity=int(data.get("quantity", 1)),
        unit_price=Decimal(str(data.get("unit_price") or 0)),
        amount=Decimal(str(data.get("amount") or 0)),
        raw_status=raw_status,
        raw_fulfillment_status=fulfillment_status,
        internal_status=internal_status,
        delivery=delivery,
        idempotency_key=data.get("idempotency_key"),
        created_at=data.get("created_at"),
        delivered_at=data.get("delivered_at"),
        raw=data,
    )


def _order_to_result(order: ResellerOrder) -> SupplierOrderResult:
    """Convert ResellerOrder to SupplierOrderResult.

    Codes are in delivery_result (persisted to DB). Only code_count is logged.
    """
    delivery_result: dict[str, Any] | None = None
    if order.delivery is not None:
        delivery_result = {
            "code_count": order.delivery.code_count,
            "codes": order.delivery.codes,           # NOT logged; persisted to DB
            "delivery_instructions": order.delivery.delivery_instructions,
            "supplier_order_id": order.supplier_order_id,
            "unit_price": str(order.unit_price),
        }
    return SupplierOrderResult(
        supplier_order_id=order.supplier_order_id,
        status=order.internal_status,
        delivery_result=delivery_result,
        raw=order.raw,
    )


class ResellerAPIProvider:
    """Reseller API supplier adapter -- Phase 3 full implementation.

    Thread safety: create one instance per thread (httpx.Client not thread-safe).
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._base_url = settings.reseller_api_base_url.rstrip("/")
        self._timeout = settings.reseller_api_timeout_seconds
        self._client = httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=self._timeout, write=10.0, pool=5.0),
        )

    def _auth_headers(self) -> dict[str, str]:
        """Build Authorization header. Key NEVER logged or in error messages."""
        return {"Authorization": f"Bearer {self.settings.reseller_api_key}"}

    def _raise_for_error_code(
        self, code: str, message: str, request_id: str, status_code: int
    ) -> None:
        suffix = f" (request_id={request_id})" if request_id else ""
        exc_class = _ERROR_CODE_MAP.get(code, ProviderError)
        raise exc_class(f"{message}{suffix}", status_code=status_code, code=code)

    def _handle_error_response(self, response: httpx.Response, path: str) -> None:
        try:
            body = response.json()
        except Exception:
            raise ProviderError(
                f"Reseller API HTTP {response.status_code} for {path} (non-JSON body)",
                status_code=response.status_code,
            )
        self._raise_for_error_code(
            str(body.get("code") or "unknown"),
            str(body.get("message") or f"HTTP {response.status_code}"),
            str(body.get("request_id") or ""),
            response.status_code,
        )

    def _get(self, path: str) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        try:
            resp = self._client.get(url, headers=self._auth_headers())
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Reseller API GET {path} timed out", code="TIMEOUT") from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"Reseller API GET {path} network error: {type(exc).__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc
        if not resp.is_success:
            self._handle_error_response(resp, path)
        try:
            return resp.json()
        except Exception as exc:
            raise ProviderContractError(f"Reseller API GET {path} non-JSON response") from exc

    def _post(
        self,
        path: str,
        json_body: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
        expected_status: int = 201,
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = {**self._auth_headers(), **(extra_headers or {})}
        try:
            resp = self._client.post(url, headers=headers, json=json_body)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Reseller API POST {path} timed out", code="TIMEOUT") from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"Reseller API POST {path} network error: {type(exc).__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc
        if resp.status_code != expected_status:
            self._handle_error_response(resp, path)
        try:
            return resp.json()
        except Exception as exc:
            raise ProviderContractError(
                f"Reseller API POST {path} non-JSON (status={resp.status_code})"
            ) from exc

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------

    def get_products(self) -> list[dict[str, Any]]:
        data = self._get("/v1/products")
        if not isinstance(data, dict) or "products" not in data:
            keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
            raise ProviderContractError(f"Reseller API /v1/products missing 'products'. Got: {keys}")
        raw = data["products"]
        if not isinstance(raw, list):
            raise ProviderContractError(f"Reseller API 'products' not a list: {type(raw).__name__}")
        result = [n for n in (self._normalize_product(i) for i in raw) if n is not None]
        logger.info("reseller_api_get_products: fetched=%d normalized=%d", len(raw), len(result))
        return result

    def _normalize_product(self, item: dict[str, Any]) -> dict[str, Any] | None:
        pid = item.get("id")
        name = item.get("name")
        raw_price = item.get("your_unit_price")
        if pid is None or not name or raw_price is None:
            logger.warning(
                "reseller_api_skip_product: id=%r name=%r your_unit_price=%r",
                pid, name, raw_price,
            )
            return None
        try:
            unit_price = Decimal(str(raw_price))
        except Exception:
            logger.warning("reseller_api_skip_product: invalid price=%r id=%s", raw_price, pid)
            return None
        stock_raw = item.get("stock")
        if stock_raw is None:
            stock, available = None, True
        else:
            try:
                stock = int(stock_raw)
            except (TypeError, ValueError):
                stock = 0
            available = stock > 0
        product_type = str(item.get("product_type") or PRODUCT_TYPE_CDK).lower()
        return {
            "supplier_product_id": str(pid),
            "id": str(pid),
            "name": str(name),
            "supplier_cost": str(unit_price),
            "currency": RESELLER_NATIVE_CURRENCY,
            "availability": available,
            "stock": stock,
            "description": item.get("description"),
            "category": "Digital Products",
            "reseller_product_type": product_type,
            "reseller_inputs": item.get("inputs") or [],
            "reseller_delivery_instructions": item.get("delivery_instructions"),
            "reseller_slug": item.get("slug") or "",
            "reseller_raw_unit_price": str(unit_price),
            "hidden_from_store": product_type == PRODUCT_TYPE_TEAM_INVITE,
        }

    def get_balance(self) -> dict[str, Any]:
        data = self._get("/v1/me")
        bal = data.get("balance")
        if bal is None:
            raise ProviderContractError(
                f"Reseller API /v1/me missing 'balance'. Got: {list(data.keys())}"
            )
        try:
            bal_dec = Decimal(str(bal))
        except Exception as exc:
            raise ProviderContractError(f"Reseller balance not a decimal: {bal!r}") from exc
        return {
            "balance": str(bal_dec),
            "currency": RESELLER_NATIVE_CURRENCY,
            "reseller_id": data.get("reseller_id"),
            "name": data.get("name"),
            "discount_percent": data.get("discount_percent"),
        }

    def get_product(self, product_id: str) -> dict[str, Any]:
        data = self._get(f"/v1/products/{product_id}")
        if isinstance(data, dict) and "id" in data:
            n = self._normalize_product(data)
            if n:
                return n
        raise ProviderContractError(
            f"Reseller API /v1/products/{product_id} returned unexpected structure"
        )

    # ------------------------------------------------------------------
    # Orders (Phase 3)
    # ------------------------------------------------------------------

    def create_order(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        *,
        inputs: dict[str, Any] | None = None,
    ) -> SupplierOrderResult:
        """Place a supplier order via POST /v1/orders (HTTP 201 response).

        Idempotency: idempotency_key must be reused on retries of the SAME order.
        A second POST with the same key returns the original order with no
        second charge. Never reuse a key across different orders.

        CDK: delivered_codes in the 201 response when status=paid -> COMPLETED.
        HTTP 201 alone does NOT mean COMPLETED -- check status + codes.

        team_invite: inputs must be provided as {field_name: value}.
        If inputs is None/empty, the API returns missing_input -> InvalidInputError.

        Security: inputs values are NEVER logged.
        """
        try:
            numeric_product_id = int(product_id)
        except (TypeError, ValueError) as exc:
            raise ProviderContractError(
                f"Reseller API product_id must be numeric, got: {product_id!r}"
            ) from exc
        if quantity < 1:
            raise ProviderContractError("Reseller API quantity must be positive")

        json_body: dict[str, Any] = {
            "product_id": numeric_product_id,
            "quantity": quantity,
        }
        if inputs:  # Only include 'inputs' key when non-empty — CDK orders must not send it
            json_body["inputs"] = inputs

        data = self._post(
            "/v1/orders",
            json_body=json_body,
            extra_headers={"Idempotency-Key": idempotency_key},
            expected_status=201,
        )
        order = _parse_order_response(data)
        # Log safe metadata only -- never log code values or input values
        logger.info(
            "reseller_create_order_ok: supplier_order_id=%s product_id=%s quantity=%d "
            "status=%r fulfillment_status=%r internal_status=%s code_count=%d has_inputs=%s",
            order.supplier_order_id, product_id, quantity,
            order.raw_status, order.raw_fulfillment_status, order.internal_status,
            order.delivery.code_count if order.delivery else 0,
            bool(inputs),  # log presence only, never values
        )
        return _order_to_result(order)

    def get_order(self, order_id: str) -> SupplierOrderResult:
        """Fetch order status via GET /v1/orders/{order_id}.

        order_id is stored as string internally; converted to int for the API.
        """
        try:
            numeric_order_id = int(order_id)
        except (TypeError, ValueError) as exc:
            raise ProviderContractError(
                f"Reseller API order_id must be numeric, got: {order_id!r}"
            ) from exc
        data = self._get(f"/v1/orders/{numeric_order_id}")
        order = _parse_order_response(data)
        logger.info(
            "reseller_get_order_ok: supplier_order_id=%s status=%r "
            "fulfillment_status=%r internal_status=%s code_count=%d",
            order.supplier_order_id, order.raw_status,
            order.raw_fulfillment_status, order.internal_status,
            order.delivery.code_count if order.delivery else 0,
        )
        return _order_to_result(order)

    def get_orders(self) -> list[dict[str, Any]]:
        """List orders (first page). Full pagination: GET /v1/orders?cursor=<id>."""
        data = self._get("/v1/orders?limit=20")
        return data.get("orders") or []

    # ------------------------------------------------------------------
    # Input correction (Phase 4 — team_invite only)
    # ------------------------------------------------------------------

    def resubmit_order_input(
        self,
        supplier_order_id: str,
        inputs: dict[str, Any],
    ) -> SupplierOrderResult:
        """Resubmit corrected buyer inputs for a team_invite order.

        Calls POST /v1/orders/{order_id}/inputs.

        Use ONLY when fulfillment_status == 'input_rejected'.
        NEVER creates a new supplier order.
        NEVER adds a fake Idempotency-Key header (not documented for this endpoint).

        Returns:
            SupplierOrderResult with the updated order status.

        Raises:
            ProviderError (status=409) if the order is already delivered or
                failed and no longer accepts corrections.
            ProviderError (TIMEOUT / HTTP_CLIENT_ERROR) on transient network failures.

        Security: inputs values are NEVER logged.
        """
        if not supplier_order_id:
            raise ProviderContractError("resubmit_order_input: supplier_order_id is required")
        if not inputs:
            raise ProviderContractError("resubmit_order_input: inputs dict must be non-empty")
        try:
            numeric_order_id = int(supplier_order_id)
        except (TypeError, ValueError) as exc:
            raise ProviderContractError(
                f"Reseller API order_id must be numeric, got: {supplier_order_id!r}"
            ) from exc

        path = f"/v1/orders/{numeric_order_id}/inputs"
        # expected_status=200: the correction endpoint returns 200, not 201.
        data = self._post(
            path,
            json_body={"inputs": inputs},
            extra_headers=None,
            expected_status=200,
        )
        order = _parse_order_response(data)
        logger.info(
            "reseller_resubmit_input_ok: supplier_order_id=%s status=%r "
            "fulfillment_status=%r internal_status=%s",
            order.supplier_order_id, order.raw_status,
            order.raw_fulfillment_status, order.internal_status,
            # Never log input field count or values here
        )
        return _order_to_result(order)
