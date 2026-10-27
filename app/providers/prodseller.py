"""ProdSeller API Provider — Provider C implementation.

API: https://prodseller.com/v1 (verified from https://prodseller.com/api-docs/)

Auth: X-API-Key: psk_<token>
Order create: POST /v1/orders -> HTTP 200/201 (returns order response with orderId, status, deliveredKey/deliveredKeys)
Order fetch:  GET /v1/orders/{id} -> HTTP 200
Balance:      GET /v1/balance -> HTTP 200

Status mapping:
  status=delivered, completed -> COMPLETED
  status=paid, pending, processing -> PROCESSING
  status=cancelled, canceled   -> CANCELLED
  status=failed               -> FAILED
  anything else               -> PROCESSING (safe default)

Error mapping:
  401 -> AuthenticationError (terminal without key rotation)
  402 -> InsufficientBalanceError (terminal without top-up)
  400 -> InvalidInputError
  404 -> InvalidProductError
  409 -> ProviderError (conflict / out of stock)
  429 -> ProviderError (rate limit)
  500 -> ProviderError (internal server error)

Security:
  PRODSELLER_API_KEY, delivery codes, delivered keys, and buyer email addresses
  are NEVER logged or included in error messages.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx

from ..config import Settings
from .base import (
    AuthenticationError,
    InsufficientBalanceError,
    InvalidInputError,
    InvalidProductError,
    ProviderContractError,
    ProviderError,
    SupplierOrderResult,
)

logger = logging.getLogger(__name__)

PRODSELLER_NATIVE_CURRENCY = "USDT"


def _map_prodseller_status(status: str) -> str:
    """Map ProdSeller API status strings to internal order status."""
    s = (status or "").lower().strip()
    if s in ("delivered", "completed"):
        return "COMPLETED"
    if s in ("paid", "pending", "processing"):
        return "PROCESSING"
    if s in ("cancelled", "canceled"):
        return "CANCELLED"
    if s in ("failed", "expired"):
        return "FAILED"
    return "PROCESSING"


class ProdSellerProvider:
    """ProdSeller API supplier adapter — Provider C implementation.

    Thread safety: create one instance per thread (httpx.Client not thread-safe).
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._base_url = settings.prodseller_api_base_url.rstrip("/")
        self._timeout = settings.prodseller_api_timeout_seconds
        self._client = httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=self._timeout, write=10.0, pool=5.0),
        )

    def _auth_headers(self) -> dict[str, str]:
        """Build X-API-Key header. Key NEVER logged or in error messages."""
        return {"X-API-Key": self.settings.prodseller_api_key}

    def _handle_error_response(self, response: httpx.Response, path: str) -> None:
        status_code = response.status_code
        err_msg = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                err_msg = str(body.get("error") or body.get("message") or "")
        except Exception:
            err_msg = ""

        display_msg = err_msg or f"HTTP {status_code}"

        if status_code == 401:
            raise AuthenticationError(
                f"ProdSeller API authentication failed ({display_msg})",
                status_code=status_code,
            )
        if status_code == 402:
            raise InsufficientBalanceError(
                f"ProdSeller API insufficient balance ({display_msg})",
                status_code=status_code,
            )
        if status_code == 400:
            raise InvalidInputError(
                f"ProdSeller API bad request: {display_msg}",
                status_code=status_code,
            )
        if status_code == 404:
            raise InvalidProductError(
                f"ProdSeller API resource not found: {display_msg}",
                status_code=status_code,
            )
        raise ProviderError(
            f"ProdSeller API error HTTP {status_code}: {display_msg}",
            status_code=status_code,
        )

    def _build_url(self, path: str) -> str:
        clean_path = "/" + path.lstrip("/")
        if self._base_url.endswith("/v1") and clean_path.startswith("/v1/"):
            return f"{self._base_url}{clean_path[3:]}"
        return f"{self._base_url}{clean_path}"

    def _get(self, path: str) -> dict[str, Any]:
        url = self._build_url(path)
        try:
            resp = self._client.get(url, headers=self._auth_headers())
        except httpx.TimeoutException as exc:
            raise ProviderError(f"ProdSeller API GET {path} timed out", code="TIMEOUT") from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"ProdSeller API GET {path} network error: {type(exc).__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc

        if not resp.is_success:
            self._handle_error_response(resp, path)

        try:
            return resp.json()
        except Exception as exc:
            raise ProviderContractError(f"ProdSeller API GET {path} non-JSON response") from exc

    def _post(
        self,
        path: str,
        json_body: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = self._build_url(path)
        headers = {**self._auth_headers(), **(extra_headers or {})}
        try:
            resp = self._client.post(url, headers=headers, json=json_body)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"ProdSeller API POST {path} timed out", code="TIMEOUT") from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                f"ProdSeller API POST {path} network error: {type(exc).__name__}",
                code="HTTP_CLIENT_ERROR",
            ) from exc

        if not resp.is_success:
            self._handle_error_response(resp, path)

        try:
            return resp.json()
        except Exception as exc:
            raise ProviderContractError(
                f"ProdSeller API POST {path} non-JSON (status={resp.status_code})"
            ) from exc

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------

    def get_products(self) -> list[dict[str, Any]]:
        data = self._get("/v1/products")
        if not isinstance(data, dict) or "products" not in data:
            keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
            raise ProviderContractError(
                f"ProdSeller API /v1/products missing 'products'. Got: {keys}"
            )
        raw = data["products"]
        if not isinstance(raw, list):
            raise ProviderContractError(
                f"ProdSeller API 'products' not a list: {type(raw).__name__}"
            )
        result = [n for n in (self._normalize_product(i) for i in raw) if n is not None]
        logger.info(
            "prodseller_api_get_products: fetched=%d normalized=%d", len(raw), len(result)
        )
        return result

    def _normalize_product(self, item: dict[str, Any]) -> dict[str, Any] | None:
        pid = item.get("id")
        name = item.get("name")
        raw_price = item.get("price")
        if pid is None or not name or raw_price is None:
            logger.warning(
                "prodseller_api_skip_product: id=%r name=%r price=%r",
                pid, name, raw_price,
            )
            return None
        try:
            unit_price = Decimal(str(raw_price))
        except Exception:
            logger.warning("prodseller_api_skip_product: invalid price=%r id=%s", raw_price, pid)
            return None

        in_stock = bool(item.get("inStock", True))
        raw_stock = item.get("stock")
        if raw_stock is not None:
            try:
                stock: int | None = int(raw_stock)
            except (TypeError, ValueError):
                stock = 0
            available = bool(stock and stock > 0)
        else:
            stock = None if in_stock else 0
            available = in_stock

        requires_email = bool(item.get("requiresEmailActivation", False))
        product_type = "team_invite" if requires_email else "cdk"
        inputs = (
            [{"name": "email", "type": "email", "label": "Email Address", "required": True}]
            if requires_email
            else []
        )

        return {
            "supplier_product_id": str(pid),
            "id": str(pid),
            "name": str(name),
            "supplier_cost": str(unit_price),
            "currency": PRODSELLER_NATIVE_CURRENCY,
            "availability": available,
            "stock": stock,
            "description": item.get("description"),
            "category": "Digital Products",
            "requires_email_activation": requires_email,
            "reseller_product_type": product_type,
            "reseller_inputs": inputs,
            "reseller_delivery_instructions": None,
            "prodseller_slug": item.get("slug") or "",
            "prodseller_raw_price": str(unit_price),
            "prodseller_public_price": str(item["publicPrice"]) if item.get("publicPrice") is not None else None,
            "hidden_from_store": False,
        }

    def get_product(self, product_id: str) -> dict[str, Any]:
        data = self._get(f"/v1/products/{product_id}")
        if isinstance(data, dict) and "id" in data:
            n = self._normalize_product(data)
            if n:
                return n
        raise ProviderContractError(
            f"ProdSeller API /v1/products/{product_id} returned unexpected structure"
        )

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------

    def get_balance(self) -> dict[str, Any]:
        data = self._get("/v1/balance")
        bal = data.get("balance")
        if bal is None:
            raise ProviderContractError(
                f"ProdSeller API /v1/balance missing 'balance'. Got: {list(data.keys())}"
            )
        try:
            bal_dec = Decimal(str(bal))
        except Exception as exc:
            raise ProviderContractError(f"ProdSeller balance not a decimal: {bal!r}") from exc

        return {
            "balance": str(bal_dec),
            "balance_usdt": str(bal_dec),
            "amount": str(bal_dec),
            "currency": PRODSELLER_NATIVE_CURRENCY,
            "telegram_id": data.get("telegramId"),
            "username": data.get("username"),
            "membership": data.get("membership"),
        }

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------

    def create_order(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        *,
        inputs: dict[str, Any] | None = None,
    ) -> SupplierOrderResult:
        """Place an order with ProdSeller.

        Sends Idempotency-Key header for safe retries.
        If inputs has email, sends 'email' (or 'emails' if quantity > 1).
        Codes and emails are NEVER logged.
        """
        if quantity < 1:
            raise ProviderContractError("ProdSeller API quantity must be positive")

        json_body: dict[str, Any] = {
            "productId": str(product_id),
            "quantity": quantity,
        }

        if inputs and inputs.get("email"):
            email_val = str(inputs["email"]).strip()
            if quantity > 1:
                json_body["emails"] = [email_val] * quantity
            else:
                json_body["email"] = email_val

        data = self._post(
            "/v1/orders",
            json_body=json_body,
            extra_headers={"Idempotency-Key": idempotency_key},
        )
        return self._parse_order_response(data)

    def get_order(self, order_id: str) -> SupplierOrderResult:
        """Poll order status by ID."""
        data = self._get(f"/v1/orders/{order_id}")
        return self._parse_order_response(data)

    def get_orders(self) -> list[dict[str, Any]]:
        """List orders (recent)."""
        data = self._get("/v1/orders")
        return data.get("orders") or []

    def _parse_order_response(self, data: dict[str, Any]) -> SupplierOrderResult:
        order_id = str(data.get("orderId") or data.get("order_id") or data.get("id") or "")
        if not order_id:
            raise ProviderContractError(
                "ProdSeller API order response missing 'orderId' field",
                raw=data,
            )

        raw_status = str(data.get("status") or "").lower()
        internal_status = _map_prodseller_status(raw_status)

        # Extract delivery keys/codes
        codes: list[str] = []
        delivered_keys = data.get("deliveredKeys")
        delivered_key = data.get("deliveredKey")

        if delivered_keys and isinstance(delivered_keys, list):
            codes = [str(k) for k in delivered_keys if k]
        elif delivered_key:
            codes = [str(delivered_key)]

        delivery_result: dict[str, Any] | None = None
        if codes:
            delivery_result = {
                "code_count": len(codes),
                "codes": codes,  # NOT logged; persisted to DB
                "delivery_instructions": None,
                "supplier_order_id": order_id,
                "unit_price": str(data.get("amount") or ""),
            }
        elif internal_status == "COMPLETED":
            # Completed without codes (e.g. activation delivered)
            delivery_result = {
                "code_count": 0,
                "codes": [],
                "delivery_instructions": "Subscription activated successfully.",
                "supplier_order_id": order_id,
                "unit_price": str(data.get("amount") or ""),
            }

        logger.info(
            "prodseller_order_response: supplier_order_id=%s raw_status=%r internal_status=%s code_count=%d",
            order_id, raw_status, internal_status, len(codes),
        )

        return SupplierOrderResult(
            supplier_order_id=order_id,
            status=internal_status,
            delivery_result=delivery_result,
            raw=data,
        )
