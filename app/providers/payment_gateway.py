from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx

from ..config import Settings
from .base import (
    PaymentCreateResult,
    PaymentStatusResult,
    ProviderContractError,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimitError,
    normalize_payment_status,
)

logger = logging.getLogger(__name__)


class Sha7nawyPaymentProvider:
    """Adapter for the documented Sha7nawy Gate collection.

    The provider intentionally keeps credentials out of request bodies, logs, and
    Telegram-facing data. The gateway uses the raw key in Authorization, as shown
    by the supplied Postman collection.
    """

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.payment_gateway_timeout_seconds)

    def _ensure_configured(self) -> None:
        if not self.settings.payment_is_configured():
            raise ProviderNotConfigured("Payment gateway credentials/base URL are not configured")

    def _url(self, path: str) -> str:
        return f"{self.settings.payment_gateway_base_url.rstrip('/')}/{path.lstrip('/')}"

    def _request(self, method: str, path: str, *, secret: bool = False, **kwargs: Any) -> dict[str, Any]:
        self._ensure_configured()
        headers = dict(kwargs.pop("headers", {}))
        headers.setdefault("Accept", "application/json")
        key = self.settings.payment_gateway_secret_key if secret else self.settings.payment_gateway_public_key
        headers["Authorization"] = key

        # DIAGNOSTIC: safe pre-request log — never prints the key value
        key_len = len(key) if key else 0
        key_suffix = key[-4:] if key_len >= 4 else ("(too short)" if key_len else "(empty)")
        logger.info(
            "payment_gateway_request: method=%s endpoint=%s auth_type=%s key_len=%d key_suffix=...%s",
            method,
            self._url(path),
            "secret" if secret else "public",
            key_len,
            key_suffix,
        )

        try:
            response = self.client.request(method, self._url(path), headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Payment gateway request failed: {exc.__class__.__name__}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            # DIAGNOSTIC: safe non-JSON response log — no keys, no auth, no wallet numbers
            _body_raw = response.text or ""
            _body_prefix = _body_raw[:400].replace("\n", " ").replace("\r", "")
            logger.warning(
                "payment_gateway_non_json_response: "
                "method=%s status=%d content_type=%r final_url=%r body_prefix=%r",
                method,
                response.status_code,
                response.headers.get("content-type", "(none)"),
                str(response.url),
                _body_prefix,
            )
            raise ProviderContractError("Payment gateway returned non-JSON data") from exc
        if not isinstance(payload, dict):
            raise ProviderContractError("Payment gateway returned an unexpected response")
        if response.status_code >= 400 or payload.get("status") is False:
            # DIAGNOSTIC: safe failure log — strip any credential-bearing keys before logging
            _SENSITIVE = {"token", "key", "secret", "authorization", "password", "api_key", "access_token"}
            safe_payload = {k: v for k, v in payload.items() if k.lower() not in _SENSITIVE}
            logger.warning(
                "payment_gateway_response_error: status=%d safe_payload=%s",
                response.status_code,
                safe_payload,
            )

            code_str = str(
                payload.get("code")
                or payload.get("error_code")
                or ""
            )
            msg_str = str(
                payload.get("message")
                or payload.get("error")
                or ""
            )
            is_rate_limited = (
                response.status_code == 429
                or "SH-4030" in code_str
                or "SH-4030" in msg_str
                or "two minutes" in msg_str.lower()
                or "دقيقتين" in msg_str
            )
            if is_rate_limited:
                retry_after = 120
                if "retry_after" in payload and str(payload["retry_after"]).isdigit():
                    retry_after = int(payload["retry_after"])
                elif "retry_after_seconds" in payload and str(payload["retry_after_seconds"]).isdigit():
                    retry_after = int(payload["retry_after_seconds"])
                elif response.headers.get("retry-after", "").isdigit():
                    retry_after = int(response.headers["retry-after"])

                raise ProviderRateLimitError(
                    message="You cannot repeat the operation except after two minutes.",
                    retry_after_seconds=retry_after,
                    status_code=429,
                    code="SH-4030",
                    supplier_message=msg_str or None,
                    raw=safe_payload,
                )

            raise ProviderError(
                f"Payment gateway rejected request ({response.status_code}): {msg_str or code_str or 'Unknown error'}",
                status_code=response.status_code,
                code=code_str or None,
                supplier_message=msg_str or None,
                raw=safe_payload,
            )
        return payload


    @staticmethod
    def _data(payload: dict[str, Any]) -> dict[str, Any]:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderContractError("Payment gateway response has no object data field")
        return data

    @staticmethod
    def _amount(value: Any) -> Decimal:
        try:
            return Decimal(str(value))
        except Exception as exc:
            raise ProviderContractError("Payment gateway returned an invalid amount") from exc

    def create_payment(self, *, order_id: str, wallet_number: str, amount: Decimal, method: str, customer_name: str, description: str, webhook_url: str) -> PaymentCreateResult:
        numeric_amount: int | float = int(amount) if amount == int(amount) else float(amount)
        body: dict[str, Any] = {
            "order_id": order_id,
            "number": wallet_number,
            "amount": numeric_amount,
            "method": method,
            "customer_name": customer_name,
            "description": description,
        }
        if webhook_url:
            body["webhook_url"] = webhook_url
        payload = self._request("POST", "/api/v2/payment/create", json=body)
        data = self._data(payload)
        # Sha7nawy V2:
        # - reference is the primary identifier
        # - transaction_id is optional on creation
        # - data.id must NOT be used as transaction_id
        tx_raw = data.get("transaction_id")
        transaction_id = (
            str(tx_raw)
            if tx_raw is not None and str(tx_raw).strip()
            else ""
        )
        reference = str(data.get("reference") or "")
        if not reference:
            raise ProviderContractError("Payment create response is missing reference")
        return PaymentCreateResult(
            transaction_id=transaction_id,
            reference=reference,
            status=normalize_payment_status(data.get("status") or "pending"),
            amount=self._amount(data.get("amount")),
            message=str(payload.get("message") or "Payment request created"),
            raw=payload,
        )

    def confirm_payment(self, *, reference: str) -> PaymentStatusResult:
        payload = self._request("POST", "/api/v2/payment/confirm", json={"reference": reference})
        return self._status_from_payload(payload)

    def get_payment_status(self, *, reference: str) -> PaymentStatusResult:
        # V2: status/info endpoint uses the payment reference, not transaction ID.
        # Authenticated with Secret Key per V2 contract.
        payload = self._request("GET", f"/api/v2/payment/info/{reference}", secret=True)
        return self._status_from_payload(payload, reference=reference)

    def _status_from_payload(self, payload: dict[str, Any], reference: str | None = None) -> PaymentStatusResult:
        data = self._data(payload)
        # V2 contract: use data["transaction_id"] only. data["id"] is NOT a valid V2 tx ID.
        tx_id = str(data.get("transaction_id") or "")
        ref = str(data.get("reference")) if data.get("reference") is not None else reference or ""
        if not ref:
            raise ProviderContractError("Payment status response is missing reference")
        return PaymentStatusResult(
            transaction_id=tx_id,
            reference=ref,
            status=normalize_payment_status(data.get("status") or "unknown"),
            amount=self._amount(data.get("amount")),
            raw=payload,
        )

